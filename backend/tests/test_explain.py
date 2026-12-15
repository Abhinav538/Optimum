"""Grounded explanations: facts, the number check, the retry, recordings and the endpoint."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.ratelimit import LLMRateLimiter
from app.benchmarks.llm_runner import served_models
from app.benchmarks.registry import get_problem
from app.config import Settings
from app.llm import explain as explain_module
from app.llm.client import LLMError
from app.llm.explain import (
    RECORDINGS_DIR,
    Explanation,
    ExplanationRecording,
    Topic,
    build_facts,
    explain_live,
    facts_hash,
    save_explanation,
    solver_summary,
    ungrounded_numbers,
)
from app.llm.prompts import load_prompt
from app.pipeline import solve_model
from tests.test_formulate_api import make_app
from tests.test_llm import FakeLLM

SETTINGS = Settings(anthropic_api_key="test-key", replay_step_delay_ms=0)

GOOD_MIX = (
    "Make 60 units of Product A and 40 of Product B for a profit of $3,600. Capacity and "
    "labor are both used up; an extra labor hour would add about $10, up to 200 hours."
)
INVENTED_MIX = "Make 60 units of Product A and 40 of Product B for a profit of $3,700."


def facts_for(problem_id: str, **overrides: float) -> tuple[Topic, dict[str, Any]]:
    built = build_facts(solve_model(get_problem(problem_id).ir, overrides=overrides))
    assert built is not None
    return built


def answer(text: str) -> str:
    return json.dumps({"explanation": text})


def run(llm: FakeLLM, topic: Topic, facts: dict[str, Any]) -> Explanation:
    return asyncio.run(explain_live(topic, facts, client=llm, settings=SETTINGS))


@pytest.fixture
def recordings_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(explain_module, "RECORDINGS_DIR", tmp_path)
    explain_module._index.cache_clear()
    yield tmp_path
    explain_module._index.cache_clear()


def record(facts: dict[str, Any], topic: Topic, text: str, example_id: str) -> None:
    save_explanation(
        ExplanationRecording(
            example_id=example_id,
            facts_hash=facts_hash(facts),
            topic=topic,
            requested_model="claude-test",
            model="claude-test",
            effort="low",
            recorded_at="2026-12-11T00:00:00+00:00",
            attempts=1,
            elapsed_ms=900,
            text=text,
            facts=facts,
        )
    )


# ---------------------------------------------------------------------------------- facts


def test_solution_facts_carry_the_reference_numbers() -> None:
    topic, facts = facts_for("product_mix")
    assert topic == "solution"
    assert facts["goal"] == "maximize Profit" and facts["objective_value"] == "$3,600"
    assert [(d["name"], d["value"]) for d in facts["decisions"]] == [
        ("Product A", "60 units"),
        ("Product B", "40 units"),
    ]
    assert facts["decisions"][0]["objective_coefficient"] == "$40 per unit"
    assert facts["decisions"][0]["plan_stays_optimal_while_coefficient_is"] == (
        "$30 per unit to $60 per unit"
    )
    capacity, labor = facts["binding_limits"]
    assert capacity["objective_change_if_limit_rises_by_one"] == "+$20 per unit"
    assert labor["name"] == "Available labor" and labor["rule"] == "2x + y ≤ 160"
    assert labor["objective_change_if_limit_rises_by_one"] == "+$10 per hour"
    assert labor["that_change_holds_while_limit_is"] == "100 hours to 200 hours"
    assert "LP relaxation" in facts["about_these_values"]
    # The IR's own prose (summary, explanations) is left out: it can quote stale numbers.
    assert "summary" not in facts


def test_facts_hash_is_stable_and_follows_the_numbers() -> None:
    _, facts = facts_for("product_mix")
    _, again = facts_for("product_mix")
    _, more_labor = facts_for("product_mix", **{"param:labor_hours": 170})
    assert facts_hash(facts) == facts_hash(again)
    assert facts_hash(more_labor) != facts_hash(facts)


def test_diagnosis_facts_for_infeasible_and_unbounded_models() -> None:
    topic, facts = facts_for("infeasible_production")
    assert topic == "diagnosis" and facts["status"] == "infeasible"
    assert [c["name"] for c in facts["conflicting_constraints"]] == [
        "Carpentry hours",
        "Chair contract",
        "Table contract",
    ]
    assert facts["single_changes_that_fix_it"][0] == {
        "change": "Raise Carpentry hours from 160 to 185 hours (+25)",
        "relative_size": "15.6%",
    }
    assert {"name": "Profit per chair", "value": "$45 per chair"} in facts["parameters"]

    topic, facts = facts_for("unbounded_promotion")
    assert topic == "diagnosis" and facts["status"] == "unbounded"
    assert facts["direction_of_unlimited_improvement"] == [
        {"name": "Cakes", "step": "0.5"},
        {"name": "Cupcakes", "step": "1"},
    ]
    assert facts["objective_change_per_step"] == "$9"


def test_nothing_to_explain_without_a_solution() -> None:
    assert build_facts(solve_model(get_problem("missing_labor").ir)) is None


def test_solver_summaries_are_grounded() -> None:
    for problem_id in ("product_mix", "transportation", "infeasible_production"):
        topic, facts = facts_for(problem_id)
        summary = solver_summary(topic, facts)
        assert summary and not ungrounded_numbers(summary, facts), (problem_id, summary)
    topic, facts = facts_for("product_mix")
    assert solver_summary(topic, facts).startswith(
        "The best plan gives a profit of $3,600 with Product A at 60 units and Product B at "
        "40 units."
    )


# ------------------------------------------------------------------------------ grounding


def test_numbers_must_come_from_the_facts() -> None:
    _, mix = facts_for("product_mix")
    assert ungrounded_numbers(GOOD_MIX, mix) == []
    assert ungrounded_numbers(INVENTED_MIX, mix) == ["3,700"]
    assert ungrounded_numbers("Profit is 3600 dollars, or $3,600.00.", mix) == []
    assert ungrounded_numbers("Both of the 2 limits bind; x1 and y2 are names.", mix) == []

    _, contracts = facts_for("infeasible_production")
    assert ungrounded_numbers("a 16% increase", contracts) == []  # rounds 15.6%
    assert ungrounded_numbers("a 15.63% increase", contracts) == ["15.63"]  # invents a digit
    assert ungrounded_numbers("60 hours for chairs and 125 for tables", contracts) == [
        "60",
        "125",
    ]
    assert ungrounded_numbers("185 hours, 14 chairs and 14 tables", contracts) == ["14"]


def test_prompt_examples_follow_their_own_rules() -> None:
    prompt = load_prompt("explain")
    examples = re.findall(r"^FACTS: (\{.*\})\n\nAnswer: (\{.*\})$", prompt, re.MULTILINE)
    assert len(examples) == 2
    for facts_json, answer_json in examples:
        facts = json.loads(facts_json)
        text = json.loads(answer_json)["explanation"]
        assert ungrounded_numbers(text, facts) == []
        assert len(text.split()) <= 90


# --------------------------------------------------------------------------------- Claude


def test_a_grounded_answer_is_returned_as_is() -> None:
    topic, facts = facts_for("product_mix")
    llm = FakeLLM([answer(GOOD_MIX)])
    out = run(llm, topic, facts)
    assert out.source == "live" and out.attempts == 1 and out.model == "claude-test"
    assert out.text == GOOD_MIX and out.facts_hash == facts_hash(facts)
    call = llm.calls[0]
    assert call["effort"] == SETTINGS.anthropic_explain_effort == "low"
    assert call["system"] == load_prompt("explain")
    message = call["messages"][0]["content"]
    assert message.startswith("FACTS:\n{") and message.endswith("Explain this plan.")
    assert json.loads(message.removeprefix("FACTS:\n").rsplit("\n\n", 1)[0]) == facts


def test_invented_numbers_are_sent_back_once() -> None:
    topic, facts = facts_for("product_mix")
    llm = FakeLLM([answer(INVENTED_MIX), answer(GOOD_MIX)])
    out = run(llm, topic, facts)
    assert out.source == "live" and out.attempts == 2 and out.text == GOOD_MIX
    retry = llm.calls[1]["messages"]
    assert retry[1] == {
        "role": "assistant",
        "content": [{"type": "text", "text": answer(INVENTED_MIX)}],
    }
    assert "not in FACTS: 3,700" in retry[2]["content"]


def test_the_solver_summary_replaces_an_answer_that_stays_ungrounded() -> None:
    topic, facts = facts_for("product_mix")
    out = run(FakeLLM([answer(INVENTED_MIX), answer(INVENTED_MIX)]), topic, facts)
    assert out.source == "solver" and out.model is None and out.attempts == 2
    assert out.text == solver_summary(topic, facts)
    assert out.note is not None and "(3,700)" in out.note


def test_an_empty_answer_is_retried() -> None:
    topic, facts = facts_for("product_mix")
    llm = FakeLLM([answer("   "), answer(GOOD_MIX)])
    assert run(llm, topic, facts).attempts == 2
    assert "was empty" in llm.calls[1]["messages"][2]["content"]


def test_a_refusal_is_reported_as_one() -> None:
    topic, facts = facts_for("product_mix")
    refusal = LLMError("refusal", "The AI declined to formulate this description.")
    with pytest.raises(LLMError, match="declined to explain this result"):
        run(FakeLLM([refusal]), topic, facts)


# ----------------------------------------------------------------------------- endpoint


def post(app: Any, ir: dict[str, Any], **body: Any) -> Any:
    with TestClient(app) as client:
        return client.post("/api/explain", json={"ir": ir, **body})


def test_endpoint_explains_live(recordings_dir: Path) -> None:
    response = post(make_app(FakeLLM([answer(GOOD_MIX)])), get_problem("product_mix").ir)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source"] == "live" and body["text"] == GOOD_MIX and body["topic"] == "solution"
    assert "usage" not in body


def test_endpoint_serves_recordings_without_a_key(recordings_dir: Path) -> None:
    topic, facts = facts_for("product_mix")
    record(facts, topic, GOOD_MIX, "product_mix")
    ir = get_problem("product_mix").ir
    app = make_app(None)
    response = post(app, ir)
    assert response.status_code == 200, response.text
    assert response.json()["source"] == "recorded"
    assert response.json()["recorded_at"] == "2026-12-11T00:00:00+00:00"
    # A slider move changes the numbers, so the recording no longer applies.
    moved = post(app, ir, overrides={"param:labor_hours": 170})
    assert moved.status_code == 503
    assert "ANTHROPIC_API_KEY" in moved.json()["detail"]
    demo = post(make_app(None, demo_mode=True), ir, overrides={"param:labor_hours": 170})
    assert demo.status_code == 503 and "only replays recorded" in demo.json()["detail"]


def test_endpoint_rejects_a_model_with_nothing_to_explain(recordings_dir: Path) -> None:
    response = post(make_app(FakeLLM([])), get_problem("missing_labor").ir)
    assert response.status_code == 422


def test_live_explanations_are_rate_limited(recordings_dir: Path) -> None:
    app = make_app(FakeLLM([answer(GOOD_MIX)]))
    app.state.llm_limiter = LLMRateLimiter(per_minute=1, per_day=10, global_per_minute=10)
    ir = get_problem("product_mix").ir
    with TestClient(app) as client:
        assert client.post("/api/explain", json={"ir": ir}).status_code == 200
        limited = client.post("/api/explain", json={"ir": ir})
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0


def test_upstream_errors_become_http_errors(recordings_dir: Path) -> None:
    ir = get_problem("product_mix").ir
    overloaded = LLMError(
        "overloaded", "The AI service is temporarily overloaded. Try again in a moment."
    )
    response = post(make_app(FakeLLM([overloaded])), ir)
    assert response.status_code == 502 and "overloaded" in response.json()["detail"]
    limited = LLMError("upstream_rate_limited", "Rate limit reached.", retry_after=12)
    response = post(make_app(FakeLLM([limited])), ir)
    assert response.status_code == 429 and response.headers["Retry-After"] == "12"


def test_config_reports_how_results_can_be_explained(recordings_dir: Path) -> None:
    def mode(app: Any) -> str:
        with TestClient(app) as client:
            return str(client.get("/api/config").json()["explanations"])

    assert mode(make_app(None)) == "off"
    assert mode(make_app(None, anthropic_api_key="k")) == "live"
    topic, facts = facts_for("product_mix")
    record(facts, topic, GOOD_MIX, "product_mix")
    assert mode(make_app(None)) == "recorded"
    assert mode(make_app(None, demo_mode=True, anthropic_api_key="k")) == "recorded"


# ---------------------------------------------------------------------------- recordings


def test_recorded_explanations_match_the_models_the_ui_serves() -> None:
    """A recording is only served for the exact facts it was written for: catch stale ones."""
    for path in sorted(RECORDINGS_DIR.glob("*.json")):
        recording = ExplanationRecording.model_validate_json(path.read_text(encoding="utf-8"))
        assert recording.facts_hash == facts_hash(recording.facts), path.name
        assert ungrounded_numbers(recording.text, recording.facts) == [], path.name
        current = set()
        for _, ir in served_models(get_problem(recording.example_id)):
            built = build_facts(solve_model(ir))
            if built is not None:
                current.add(facts_hash(built[1]))
        assert recording.facts_hash in current, (
            f"{path.name} no longer matches its example; re-record it with "
            f"optimum-bench explain {recording.example_id} --record --force"
        )
