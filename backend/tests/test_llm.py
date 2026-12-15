"""The Claude layer without network: schema, prompt examples, repair loop, replay, errors."""

from __future__ import annotations

import asyncio
import itertools
import json
import re
from collections.abc import AsyncIterator, Sequence
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest

from app.benchmarks.grading import grade_model
from app.benchmarks.registry import get_problem, load_problems
from app.config import Settings
from app.ir.schema import ModelIR
from app.ir.validate import Limits, analyze_ir
from app.llm.client import (
    FALLBACK_BETA,
    ClaudeClient,
    LLMError,
    LLMReply,
    TextProgress,
    to_reply,
    translate_error,
)
from app.llm.formulate import (
    ErrorEvent,
    Event,
    ProgressTracker,
    ResultEvent,
    StatusEvent,
    evaluate_answer,
    formulate_live,
    repair_message,
    strip_invented_values,
)
from app.llm.prompts import load_prompt
from app.llm.schema import (
    FormulationOutput,
    _strict,
    formulation_schema,
    to_ir,
    union_properties,
)
from app.pipeline import solve_model

SETTINGS = Settings(anthropic_api_key="test-key", replay_step_delay_ms=0)


def as_answer(ir: dict[str, Any]) -> dict[str, Any]:
    """A model in IR form, written the way Claude answers (the format of app.llm.schema)."""
    model = ModelIR.model_validate(ir)
    elements = {s.name: s.elements for s in model.sets}
    parameters = []
    for p in model.parameters:
        entries = [e.model_dump() for e in p.entries]
        if p.default is not None:  # an answer lists every key
            listed = {tuple(e.key) for e in p.entries}
            keys = itertools.product(*(elements[s] for s in p.index_sets))
            entries += [{"key": list(k), "value": p.default} for k in keys if k not in listed]
        parameters.append(
            {
                **p.model_dump(include={"name", "label", "index_sets", "value"}),
                "unit": p.unit or "",
                "entries": entries,
                "source_text": p.source_text or "",
            }
        )
    variables = []
    for v in model.variables:
        implied_upper = 1.0 if v.domain == "binary" else None
        assert v.lower_bound in (0.0, None) and v.upper_bound in (None, implied_upper), v
        variables.append(
            {
                **v.model_dump(include={"name", "label", "index_sets", "domain"}),
                "unit": v.unit or "",
                "nonnegative": v.lower_bound is not None,
            }
        )
    return {
        "name": model.name,
        "summary": model.summary,
        "sets": [s.model_dump() for s in model.sets],
        "parameters": parameters,
        "variables": variables,
        "objective": {**model.objective.model_dump(), "unit": model.objective.unit or ""},
        "constraints": [
            {**c.model_dump(), "forall": c.forall or "", "source_text": c.source_text or ""}
            for c in model.constraints
        ],
        "assumptions": model.assumptions,
        "missing_info": [m.model_dump() for m in model.missing_info],
    }


def answer_for(ir: dict[str, Any]) -> str:
    return json.dumps({"kind": "model", "message": "", "model": as_answer(ir)})


class FakeLLM:
    """Streams scripted answers; records every request it receives."""

    model = "claude-test"

    def __init__(self, answers: Sequence[str | LLMError]) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    async def stream_json(
        self,
        *,
        system: str,
        messages: Sequence[dict[str, Any]],
        schema: dict[str, Any],
        effort: str,
        max_tokens: int,
        deadline: float | None = None,
    ) -> AsyncIterator[TextProgress | LLMReply]:
        self.calls.append({"system": system, "messages": list(messages), "effort": effort})
        answer = self.answers.pop(0)
        if isinstance(answer, LLMError):
            raise answer
        for end in range(37, len(answer), 37):  # keys get split across deltas
            yield TextProgress(answer[:end])
        yield LLMReply(
            text=answer,
            content=[{"type": "text", "text": answer}],
            model=self.model,
            stop_reason="end_turn",
            usage={"input_tokens": 100, "output_tokens": 50},
        )


async def collect(events: AsyncIterator[Event]) -> list[Event]:
    return [e async for e in events]


def run_live(llm: FakeLLM, prompt: str) -> list[Event]:
    return asyncio.run(
        collect(formulate_live(prompt, client=llm, settings=SETTINGS, limits=Limits()))
    )


# ------------------------------------------------------------------------------- schema


def _objects(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if node.get("type") == "object":
            found.append(node)
        for value in node.values():
            found += _objects(value)
    elif isinstance(node, list):
        for item in node:
            found += _objects(item)
    return found


def _keywords(node: Any) -> set[str]:
    """JSON Schema keywords used anywhere (property and definition names excluded)."""
    found: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("properties", "$defs"):
                for sub in value.values():
                    found |= _keywords(sub)
            else:
                found.add(key)
                found |= _keywords(value)
    elif isinstance(node, list):
        for item in node:
            found |= _keywords(item)
    return found


def test_schema_fits_structured_output_limits() -> None:
    schema = formulation_schema()
    objects = _objects(schema)
    assert len(objects) >= 8
    for obj in objects:
        assert obj["additionalProperties"] is False
        assert obj["required"] == list(obj["properties"])  # nothing optional
    # Unions inflate the grammar the API compiles from the schema: it rejected one with ten.
    assert union_properties(schema) == ["Parameter.value", "model"]
    assert not _keywords(schema) & {"maxLength", "minLength", "default", "title"}
    assert "ir_version" not in schema["$defs"]["Model"]["properties"]
    assert "pattern" in schema["$defs"]["Variable"]["properties"]["name"]


def test_keyword_stripping_keeps_fields_named_like_keywords() -> None:
    raw = {"type": "object", "properties": {"default": {"type": "number", "default": 0}}}
    assert _strict(raw)["properties"] == {"default": {"type": "number"}}
    assert _strict(raw)["required"] == ["default"]


def _conforms(value: Any, schema: dict[str, Any], defs: dict[str, Any]) -> bool:
    """Tiny structural check: every object carries exactly the required keys."""
    if "$ref" in schema:
        return _conforms(value, defs[schema["$ref"].split("/")[-1]], defs)
    if "anyOf" in schema:
        return any(_conforms(value, s, defs) for s in schema["anyOf"])
    kind = schema.get("type")
    if kind == "object":
        return (
            isinstance(value, dict)
            and set(value) == set(schema["required"])
            and all(_conforms(value[k], schema["properties"][k], defs) for k in value)
        )
    if kind == "array":
        return isinstance(value, list) and all(_conforms(v, schema["items"], defs) for v in value)
    if "enum" in schema:
        return value in schema["enum"]
    if kind == "null":
        return value is None
    if kind == "string":
        return isinstance(value, str) and (
            "pattern" not in schema
            or re.fullmatch(schema["pattern"].strip("^$"), value) is not None
        )
    if kind in ("number", "integer"):
        return isinstance(value, int | float) and not isinstance(value, bool)
    return True


def _prompt_examples() -> list[tuple[str, str]]:
    text = load_prompt("nl_to_ir")
    pairs = re.findall(r"<description>\n(.*?)\n</description>\s*```json\n(.*?)\n```", text, re.S)
    assert len(pairs) == 3
    return pairs


@pytest.mark.parametrize("index", [0, 1, 2])
def test_prompt_examples_are_valid_answers(index: int) -> None:
    """The worked examples in the system prompt must be answers the pipeline accepts."""
    description, answer = _prompt_examples()[index]
    data = json.loads(answer)
    schema = formulation_schema()
    assert _conforms(data, schema, schema["$defs"])
    FormulationOutput.model_validate(data)
    evaluation = evaluate_answer(answer, description, Limits())
    if data["kind"] == "cannot_formulate":
        assert evaluation.kind == "cannot_formulate" and evaluation.message
        return
    report = evaluation.report
    assert not report.blocking_errors, report.blocking_errors
    assert not [i for i in report.issues if i.severity == "warning"], report.issues
    assert "SOURCE_NOT_FOUND" not in {i.code for i in report.issues}
    assert evaluation.notes == []
    if data["model"]["missing_info"]:
        assert [n.param for n in report.needs_input] == ["butter_supply"]
        assert all(n.flagged for n in report.needs_input)
    else:
        assert evaluation.ir is not None
        result = solve_model(evaluation.ir)
        assert result.solution is not None and result.solution.status == "optimal"


# ---------------------------------------------------------------------- answer format


def test_answers_become_ir() -> None:
    answer = as_answer(get_problem("transportation").ir)
    answer["parameters"][0]["unit"] = ""
    answer["parameters"][0]["source_text"] = "  "
    answer["constraints"][0]["forall"] = ""
    answer["objective"]["unit"] = ""
    answer["variables"][0]["nonnegative"] = False
    ir = to_ir(answer)
    assert ir["ir_version"] == "1.0"
    assert ir["parameters"][0]["unit"] is None and ir["parameters"][0]["source_text"] is None
    assert ir["constraints"][0]["forall"] is None and ir["objective"]["unit"] is None
    variable = ir["variables"][0]
    assert "nonnegative" not in variable
    assert variable["lower_bound"] is None and variable["upper_bound"] is None
    assert "nonnegative" in answer["variables"][0]  # the answer itself is left as it was


def test_an_unexpected_answer_field_is_left_for_the_validator() -> None:
    answer = as_answer(get_problem("product_mix").ir)
    answer["variables"][0]["nonnegative"] = "yes"
    report, _ = analyze_ir(to_ir(answer))
    assert not report.ok
    assert any(i.code == "SCHEMA" and "nonnegative" in i.path for i in report.issues)


@pytest.mark.parametrize("problem", load_problems(), ids=lambda p: p.id)
def test_every_benchmark_model_can_be_written_as_an_answer(problem: Any) -> None:
    answer = {"kind": "model", "message": "", "model": as_answer(problem.ir)}
    schema = formulation_schema()
    assert _conforms(answer, schema, schema["$defs"])
    FormulationOutput.model_validate(answer)
    grade = grade_model(problem, to_ir(answer["model"]))
    assert grade.ok, grade.detail


# ------------------------------------------------------------------------- evaluation


def test_invented_values_for_missing_numbers_are_removed() -> None:
    ir = get_problem("missing_labor").ir
    model = json.loads(json.dumps(ir))
    labor = next(p for p in model["parameters"] if p["name"] == "labor_hours")
    labor["value"] = 200  # a "placeholder" the model was told not to invent
    labor["source_text"] = "labor hours are limited"
    notes = strip_invented_values(model)
    assert labor["value"] is None and labor["source_text"] is None
    assert len(notes) == 1 and "200" in notes[0]


def test_evaluate_reports_bad_json_and_missing_model() -> None:
    assert evaluate_answer("{not json", "p", Limits()).report.errors[0].code == "SCHEMA"
    evaluation = evaluate_answer('{"kind": "model", "message": "", "model": null}', "p", Limits())
    assert evaluation.report.errors[0].path == "/model"
    rejected = evaluate_answer('{"kind": "Cannot_Formulate", "message": "Nope"}', "p", Limits())
    assert rejected.kind == "cannot_formulate"


def test_progress_tracker_finds_sections_across_deltas() -> None:
    text = answer_for(get_problem("transportation").ir)
    tracker = ProgressTracker()
    steps: list[str] = []
    for end in range(5, len(text) + 5, 5):
        steps += tracker.update(text[:end])
    assert steps == ["data", "variables", "constraints"]


def test_repair_message_lists_errors_precisely() -> None:
    ir = get_problem("product_mix").ir
    broken = json.loads(json.dumps(ir))
    broken["constraints"][1]["lhs"] = "labour_a*x + labor_b*y"
    report = evaluate_answer(answer_for(broken), get_problem("product_mix").prompt, Limits()).report
    message = repair_message(report)
    assert "UNDEFINED" in message and "/constraints/1/lhs" in message and "labour_a" in message
    assert "missing_info" in message


# ------------------------------------------------------------------------- live stream


def test_live_formulation_streams_progress_then_result() -> None:
    problem = get_problem("product_mix")
    llm = FakeLLM([answer_for(problem.ir)])
    events = run_live(llm, problem.prompt)
    steps = [e.step for e in events if isinstance(e, StatusEvent)]
    assert steps == ["read", "data", "variables", "constraints", "validate"]
    result = events[-1]
    assert isinstance(result, ResultEvent)
    assert result.validation.ok and result.source.kind == "live" and result.source.attempts == 1
    assert result.source.usage == {"input_tokens": 100, "output_tokens": 50}
    assert result.ir["ir_version"] == "1.0"
    assert "<description>" in llm.calls[0]["messages"][0]["content"]
    assert llm.calls[0]["effort"] == SETTINGS.anthropic_effort
    assert "never invent" in llm.calls[0]["system"].lower()


def test_one_repair_turn_with_the_validation_errors() -> None:
    problem = get_problem("product_mix")
    broken = json.loads(json.dumps(problem.ir))
    broken["objective"]["expression"] = "profit_a*x*y"  # nonlinear
    first, fixed = answer_for(broken), answer_for(problem.ir)
    llm = FakeLLM([first, fixed])
    events = run_live(llm, problem.prompt)
    labels = [e.label for e in events if isinstance(e, StatusEvent)]
    assert labels[-1].startswith("Fixing 1 validation issue")
    result = events[-1]
    assert isinstance(result, ResultEvent) and result.validation.ok
    assert result.source.attempts == 2
    assert result.source.usage["input_tokens"] == 200  # both attempts counted
    assert [i.code for i in result.repaired_issues] == ["NONLINEAR"]
    second = llm.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert second[1]["content"] == [{"type": "text", "text": first}]  # passed back unchanged
    assert "NONLINEAR" in second[2]["content"]


def test_still_invalid_after_repair_returns_the_model_with_its_issues() -> None:
    problem = get_problem("product_mix")
    broken = json.loads(json.dumps(problem.ir))
    broken["constraints"][0]["rhs"] = "missing_param"
    llm = FakeLLM([answer_for(broken), answer_for(broken)])
    result = run_live(llm, problem.prompt)[-1]
    assert isinstance(result, ResultEvent)
    assert not result.validation.ok and result.source.attempts == 2
    assert len(llm.calls) == 2  # never more than one repair


def test_missing_numbers_become_questions_not_repairs() -> None:
    problem = get_problem("missing_labor")
    llm = FakeLLM([answer_for(problem.ir)])
    result = run_live(llm, problem.prompt)[-1]
    assert isinstance(result, ResultEvent) and len(llm.calls) == 1
    assert [n.param for n in result.validation.needs_input] == ["labor_hours"]


def test_cannot_formulate_and_api_errors_end_the_stream() -> None:
    rejected = json.dumps({"kind": "cannot_formulate", "message": "Not a decision.", "model": None})
    events = run_live(FakeLLM([rejected]), "Tell me a joke")
    assert isinstance(events[-1], ErrorEvent) and events[-1].code == "cannot_formulate"
    assert events[-1].message == "Not a decision."
    events = run_live(FakeLLM([LLMError("overloaded", "Busy.")]), "x")
    assert isinstance(events[-1], ErrorEvent) and events[-1].code == "overloaded"


# ------------------------------------------------------------------------------- client


def _message(content: list[Any], stop: str = "end_turn", **kw: Any) -> SimpleNamespace:
    usage = SimpleNamespace(
        input_tokens=10,
        output_tokens=5,
        cache_creation_input_tokens=None,
        cache_read_input_tokens=0,
    )
    return SimpleNamespace(
        content=content, stop_reason=stop, model="claude-opus-5-5", usage=usage, **kw
    )


def _block(kind: str, text: str = "") -> SimpleNamespace:
    return SimpleNamespace(type=kind, text=text)


def test_reply_uses_the_text_after_a_fallback_and_checks_stop_reasons() -> None:
    reply = to_reply(
        _message(
            [_block("thinking"), _block("text", '{"par'), _block("fallback"), _block("text", "{}")]
        )
    )
    assert reply.text == "{}" and reply.usage == {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_input_tokens": 0,
    }
    with pytest.raises(LLMError) as refusal:
        to_reply(_message([], stop="refusal", stop_details=SimpleNamespace(category="cyber")))
    assert refusal.value.code == "refusal"
    with pytest.raises(LLMError) as truncated:
        to_reply(_message([_block("text", "{")], stop="max_tokens"))
    assert truncated.value.code == "truncated"


def _status_error(cls: type[anthropic.APIStatusError], status: int, **headers: str) -> Any:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request, headers=headers)
    return cls("boom", response=response, body={"error": {"type": "x", "message": "bad thing"}})


def test_api_errors_become_actionable_messages() -> None:
    model = "claude-opus-5-5"
    assert translate_error(_status_error(anthropic.AuthenticationError, 401), model).code == "auth"
    limited = translate_error(
        _status_error(anthropic.RateLimitError, 429, **{"retry-after": "12"}), model
    )
    assert limited.code == "upstream_rate_limited" and limited.retry_after == 12
    assert (
        translate_error(_status_error(anthropic.OverloadedError, 529), model).code == "overloaded"
    )
    bad = translate_error(_status_error(anthropic.BadRequestError, 400), model)
    assert bad.code == "bad_request" and "bad thing" in bad.message
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    assert translate_error(anthropic.APITimeoutError(request), model).code == "timeout"
    assert (
        translate_error(anthropic.APIConnectionError(request=request), model).code == "connection"
    )


class _FakeStream:
    def __init__(self, events: list[Any], final: Any) -> None:
        self._events, self._final = events, final

    async def __aenter__(self) -> _FakeStream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def __aiter__(self) -> AsyncIterator[Any]:
        async def gen() -> AsyncIterator[Any]:
            for event in self._events:
                yield event

        return gen()

    async def get_final_message(self) -> Any:
        return self._final


def test_claude_client_request_parameters() -> None:
    sent: dict[str, Any] = {}
    final = _message([_block("text", "{}")])

    def stream(**params: Any) -> _FakeStream:
        sent.update(params)
        events = [
            SimpleNamespace(type="text", snapshot="{"),
            SimpleNamespace(type="text", snapshot="{}"),
        ]
        return _FakeStream(events, final)

    sdk = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    client = ClaudeClient(SETTINGS, sdk=sdk)  # type: ignore[arg-type]

    async def run() -> list[Any]:
        return [
            u
            async for u in client.stream_json(
                system="SYS",
                messages=[{"role": "user", "content": "hi"}],
                schema={"type": "object"},
                effort="high",
                max_tokens=1000,
            )
        ]

    updates = asyncio.run(run())
    assert [type(u).__name__ for u in updates] == ["TextProgress", "TextProgress", "LLMReply"]
    assert sent["model"] == SETTINGS.anthropic_model
    assert sent["thinking"] == {"type": "adaptive"}
    assert sent["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": {"type": "object"}},
    }
    assert sent["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert sent["fallbacks"] == "default" and sent["betas"] == [FALLBACK_BETA]
    no_fallback = ClaudeClient(
        Settings(anthropic_api_key="k", anthropic_fallbacks=False),
        sdk=sdk,  # type: ignore[arg-type]
    )
    params = no_fallback._params(system="s", messages=[], max_tokens=1, output_config={})
    assert "fallbacks" not in params and "betas" not in params
