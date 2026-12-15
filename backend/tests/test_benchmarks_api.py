"""The Benchmarks page's API: list the suite and grade models against the known optima."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.benchmarks.registry import get_problem, load_problems
from app.config import get_settings
from app.llm.replay import Recording
from app.main import create_app
from tests.test_llm import answer_for

IDS = [p.id for p in load_problems()]


@pytest.fixture
def client() -> Iterator[TestClient]:
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        yield c


def check(client: TestClient, benchmark: str, **body: Any) -> dict[str, Any]:
    response = client.post(f"/api/benchmarks/{benchmark}/check", json=body)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def test_lists_every_benchmark_with_its_known_optimum(client: TestClient) -> None:
    listed = client.get("/api/benchmarks").json()
    assert [b["id"] for b in listed] == IDS
    assert len(listed) >= 12
    mix = listed[0]
    assert mix["id"] == "product_mix"
    assert mix["expected"] == {
        "status": "optimal",
        "objective": 3600,
        "objective_name": "Profit",
        "objective_unit": "$",
        "sense": "maximize",
        "reference": mix["expected"]["reference"],
        "needs_input": [],
    }
    assert mix["size"] == {"problem_class": "IP", "variables": 2, "constraints": 2}
    missing = next(b for b in listed if b["id"] == "missing_labor")
    assert missing["expected"]["needs_input"] == ["labor_hours"]
    # Sized as it is solved, with the number it asks for entered
    assert missing["size"] == {"problem_class": "IP", "variables": 2, "constraints": 2}


@pytest.mark.parametrize("benchmark", IDS)
def test_every_reference_model_passes(client: TestClient, benchmark: str) -> None:
    result = check(client, benchmark, source="reference")
    assert result["ok"], result["detail"]
    assert result["source"] == "reference" and result["solver"]


def test_a_wrong_model_fails_with_the_reason(client: TestClient) -> None:
    ir = copy.deepcopy(get_problem("product_mix").ir)
    ir["parameters"][0]["value"] = 50  # profit of A misread as $50
    result = check(client, "product_mix", source="model", ir=ir)
    assert result == {
        "id": "product_mix",
        "source": "model",
        "ok": False,
        "detail": "objective 4200, expected 3600",
        "status": "optimal",
        "objective": 4200,
        "solver": result["solver"],
        "solve_time_ms": result["solve_time_ms"],
        "recording": None,
    }


def test_inventing_a_missing_number_fails(client: TestClient) -> None:
    ir = copy.deepcopy(get_problem("missing_labor").ir)
    ir["parameters"][-1]["value"] = 160  # the prompt never says 160
    ir["missing_info"] = []
    result = check(client, "missing_labor", source="model", ir=ir)
    assert not result["ok"]
    assert result["detail"] == "asked for nothing; expected 1 question(s)"


def test_asking_for_the_missing_number_passes(client: TestClient) -> None:
    result = check(client, "missing_labor", source="model", ir=get_problem("missing_labor").ir)
    assert result["ok"], result["detail"]
    assert result["objective"] == 3600


def test_an_invalid_model_fails_without_crashing(client: TestClient) -> None:
    ir = copy.deepcopy(get_problem("product_mix").ir)
    ir["constraints"][0]["lhs"] = "x + z"
    result = check(client, "product_mix", source="model", ir=ir)
    assert not result["ok"] and result["detail"].startswith("invalid model: Unknown name 'z'")
    result = check(client, "product_mix", source="model", ir={"nonsense": True})
    assert not result["ok"] and result["detail"].startswith("invalid model")


def test_a_recorded_answer_is_graded(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    problem = get_problem("knapsack")
    recording = Recording(
        example_id="knapsack",
        prompt=problem.prompt,
        requested_model="claude-opus-5-5",
        model="claude-opus-5-5",
        effort="high",
        recorded_at="2026-12-11T10:00:00Z",
        attempts=1,
        elapsed_ms=21_000,
        usage={"output_tokens": 1234},
        output=json.loads(answer_for(problem.ir)),
    )
    monkeypatch.setattr("app.api.benchmarks.find_recording", lambda prompt: recording)
    result = check(client, "knapsack", source="recorded")
    assert result["ok"] and result["objective"] == 292
    assert result["recording"] == {
        "model": "claude-opus-5-5",
        "recorded_at": "2026-12-11T10:00:00Z",
        "attempts": 1,
        "elapsed_ms": 21_000,
        "output_tokens": 1234,
    }
    listed = client.get("/api/benchmarks").json()
    assert all(b["recording"]["model"] == "claude-opus-5-5" for b in listed)


def test_a_recorded_refusal_fails(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    recording = Recording(
        example_id="knapsack",
        prompt=get_problem("knapsack").prompt,
        requested_model="m",
        model="m",
        effort="high",
        recorded_at="2026-12-11T10:00:00Z",
        attempts=1,
        elapsed_ms=1,
        output={"kind": "cannot_formulate", "message": "Not a decision problem."},
    )
    monkeypatch.setattr("app.api.benchmarks.find_recording", lambda prompt: recording)
    result = check(client, "knapsack", source="recorded")
    assert not result["ok"]
    assert result["detail"] == "The AI did not formulate it: Not a decision problem."


def test_missing_things_are_clear_errors(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.api.benchmarks.find_recording", lambda prompt: None)
    response = client.post("/api/benchmarks/knapsack/check", json={"source": "recorded"})
    assert response.status_code == 404
    assert response.json()["detail"] == "No answer is recorded for 'knapsack'."
    response = client.post("/api/benchmarks/nope/check", json={"source": "reference"})
    assert response.status_code == 404
    response = client.post("/api/benchmarks/knapsack/check", json={"source": "model"})
    assert response.status_code == 422
