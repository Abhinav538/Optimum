"""Plain-English explanations of solver results, grounded in the solver's own numbers.

Claude never sees the model to solve and never decides anything here. It gets FACTS, a
small JSON digest of what the solver reported (the plan, the binding limits and what an
extra unit of each is worth, or the conflict and the changes that remove it), and writes
a few sentences for the person who described the problem.

Every number in the answer is checked against FACTS. An answer that cites a number FACTS
does not contain goes back to Claude once, with those numbers listed; if the second
answer still cites one, the solver's own summary is returned instead.

Explanations of the example models as first shown are recorded (``optimum-bench explain
--record``) and served by the hash of their FACTS in every mode, so they also work
without an API key. Moving a slider changes the facts, and with them the hash.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.analysis.diagnosis import Diagnosis
from app.analysis.links import format_money, format_number, singular_unit
from app.config import Settings
from app.llm.client import LLMClient, LLMError, LLMReply
from app.llm.prompts import load_prompt
from app.pipeline import ModelResult, SolutionPayload

Topic = Literal["solution", "diagnosis"]

MAX_DECISIONS = 12
MAX_LIMITS = 10
MAX_PARAMETERS = 12
MAX_TOKENS = 4096  # adaptive thinking at low effort plus a short answer
TIMEOUT_S = 60.0
SMALL_INTEGER = 12  # counts such as "both limits" or "3 constraints" need no grounding

RECORDINGS_DIR = Path(__file__).parent / "recordings" / "explanations"

ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"explanation": {"type": "string"}},
    "required": ["explanation"],
    "additionalProperties": False,
}


class Explanation(BaseModel):
    topic: Topic
    text: str
    source: Literal["live", "recorded", "solver"]  # live: written by the model just now
    model: str | None = None  # the model that wrote it (None for the solver's own summary)
    attempts: int = 0
    elapsed_ms: float | None = None
    recorded_at: str | None = None
    note: str | None = None
    facts_hash: str
    usage: dict[str, int] = Field(default_factory=dict, exclude=True)


class ExplanationRecording(BaseModel):
    example_id: str
    facts_hash: str
    topic: Topic
    requested_model: str
    model: str
    effort: str
    recorded_at: str  # ISO 8601, UTC
    attempts: int
    elapsed_ms: float
    usage: dict[str, int] = Field(default_factory=dict)
    text: str
    facts: dict[str, Any]  # what Claude was given, kept for review


# ---------------------------------------------------------------------------- formatting

_CURRENCY = ("$", "€", "£", "¥", "₹")


def _amount(value: float, unit: str | None) -> str:
    """'$3,600', '$288.80', '$40 per unit', '160 hours', '15%': amounts as the UI writes them."""
    u = (unit or "").strip()
    money = bool(u) and u[0] in _CURRENCY
    number = format_money(abs(value)) if money else format_number(abs(value))
    sign = "-" if value < 0 and number != "0" else ""
    if not u:
        return f"{sign}{number}"
    if money:
        rest = u[1:].strip()
        if rest.startswith("/"):
            rest = f"per {rest[1:].strip()}"
        return f"{sign}{u[0]}{number}{f' {rest}' if rest else ''}"
    if u in ("%", "percent"):
        return f"{sign}{number}%"
    if u.startswith("/"):
        u = f"per {u[1:].strip()}"
    return f"{sign}{number} {u}"


def _per(objective_unit: str | None, unit: str | None) -> str | None:
    """The unit of a coefficient: '$/unit' for profit per unit of a product."""
    if not objective_unit:
        return None
    return f"{objective_unit}/{singular_unit(unit)}" if unit else objective_unit


def _rate(value: float, objective_unit: str | None, unit: str | None) -> str:
    """'+$10 per hour': a signed change in the objective per unit of something."""
    sign = "+" if value > 1e-12 else "-" if value < -1e-12 else ""
    amount = _amount(abs(value), objective_unit)
    return f"{sign}{amount} per {singular_unit(unit) if unit else 'unit'}"


def _range(lower: float | None, upper: float | None, unit: str | None) -> str:
    if lower is None and upper is None:
        return "any value"
    if lower is None:
        return f"at most {_amount(upper or 0.0, unit)}"
    if upper is None:
        return f"at least {_amount(lower, unit)}"
    if abs(upper - lower) < 1e-9:
        return f"exactly {_amount(lower, unit)}"
    return f"{_amount(lower, unit)} to {_amount(upper, unit)}"


def _percent(ratio: float) -> str:
    text = f"{ratio * 100:.1f}"
    return f"{text.removesuffix('.0')}%"


# --------------------------------------------------------------------------------- facts


def build_facts(result: ModelResult) -> tuple[Topic, dict[str, Any]] | None:
    """What Claude may say about this result, or None when there is nothing to explain."""
    solution = result.solution
    if solution is None:
        return None
    if result.diagnosis is not None:
        return "diagnosis", _diagnosis_facts(result, solution, result.diagnosis)
    if solution.objective is None:
        return None
    return "solution", _solution_facts(result, solution)


def facts_hash(facts: dict[str, Any]) -> str:
    canonical = json.dumps(facts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _header(result: ModelResult, solution: SolutionPayload) -> dict[str, Any]:
    name = str((result.ir or {}).get("name") or "").strip()
    facts: dict[str, Any] = {
        "problem": name or "Optimization model",
        "goal": f"{solution.sense} {solution.objective_name}",
    }
    if solution.objective_unit:
        facts["objective_unit"] = solution.objective_unit
    return facts


def _parameters(result: ModelResult) -> list[dict[str, str]]:
    """The model's adjustable numbers (the sliders), so Claude can cite them by name."""
    return [{"name": t.label, "value": _amount(t.value, t.unit)} for t in result.tunables][
        :MAX_PARAMETERS
    ]


def _solution_facts(result: ModelResult, solution: SolutionPayload) -> dict[str, Any]:
    unit = solution.objective_unit
    facts = _header(result, solution)
    facts["status"] = (
        "optimal" if solution.status == "optimal" else "feasible but not proven optimal"
    )
    facts["objective_value"] = _amount(solution.objective or 0.0, unit)
    if solution.status != "optimal" and solution.mip_gap is not None:
        facts["largest_possible_improvement"] = _percent(solution.mip_gap)

    report = result.sensitivity
    ranging = {v.index: v for v in report.variables} if report else {}
    plan = [v for v in solution.variables if v.value is not None and abs(v.value) > 1e-9]
    decisions: list[dict[str, Any]] = []
    for v in plan[:MAX_DECISIONS]:
        item: dict[str, Any] = {
            "symbol": v.label,
            "name": v.title,
            "value": _amount(v.value or 0.0, v.unit),
        }
        if (s := ranging.get(v.index)) is not None:
            per = _per(unit, v.unit)
            item["objective_coefficient"] = _amount(s.cost, per)
            if not s.fixed:
                item["plan_stays_optimal_while_coefficient_is"] = _range(
                    s.cost_lower, s.cost_upper, per
                )
        decisions.append(item)
    facts["decisions"] = decisions
    if len(plan) > MAX_DECISIONS:
        facts["more_decisions_not_listed"] = len(plan) - MAX_DECISIONS
    facts["decisions_at_zero"] = len(solution.variables) - len(plan)

    if report is not None:
        binding = sorted((r for r in report.rows if r.binding), key=lambda r: -abs(r.shadow_price))
        facts["binding_limits"] = [
            {
                "name": r.title,
                "rule": r.expression,
                "limit": _amount(r.rhs, r.unit),
                "used": _amount(r.activity, r.unit),
                "objective_change_if_limit_rises_by_one": _rate(r.shadow_price, unit, r.unit),
                "that_change_holds_while_limit_is": _range(r.rhs_lower, r.rhs_upper, r.unit),
            }
            for r in binding[:MAX_LIMITS]
        ]
        facts["limits_with_room"] = [
            {
                "name": r.title,
                "rule": r.expression,
                "limit": _amount(r.rhs, r.unit),
                "used": _amount(r.activity, r.unit),
                "margin": _amount(abs(r.slack), r.unit),
            }
            for r in report.rows
            if not r.binding
        ][:MAX_LIMITS]
        if report.method != "lp":
            facts["about_these_values"] = report.note
    else:
        rows = [c for c in solution.constraints if c.binding is not None]
        facts["binding_limits"] = [
            {"name": c.title, "limit": format_number(c.rhs)} for c in rows if c.binding
        ][:MAX_LIMITS]
    facts["parameters"] = _parameters(result)
    return facts


def _diagnosis_facts(
    result: ModelResult, solution: SolutionPayload, d: Diagnosis
) -> dict[str, Any]:
    facts = _header(result, solution)
    facts["status"] = d.kind
    facts["decisions"] = [
        {"symbol": v.label, "name": v.title, **({"unit": v.unit} if v.unit else {})}
        for v in solution.variables[:MAX_DECISIONS]
    ]
    facts["solver_summary"] = d.summary
    if d.conflict:
        facts["conflicting_constraints"] = [
            {"name": c.title, "rule": c.expression, "limit": _amount(c.rhs, c.unit)}
            for c in d.conflict[:MAX_LIMITS]
        ]
        facts["conflict_is_minimal"] = d.conflict_complete
    if d.fixes:
        facts["single_changes_that_fix_it"] = [
            {"change": f.text, **({"relative_size": _percent(f.relative)} if f.relative else {})}
            for f in d.fixes
        ]
    if d.combined_fix:
        facts["changes_that_fix_it_together"] = [f.text for f in d.combined_fix]
    if d.ray:
        facts["direction_of_unlimited_improvement"] = [
            {"name": s.title, "step": format_number(s.step)} for s in d.ray[:MAX_DECISIONS]
        ]
        if d.objective_rate is not None:
            facts["objective_change_per_step"] = _amount(d.objective_rate, solution.objective_unit)
    if d.notes:
        facts["notes"] = d.notes
    facts["parameters"] = _parameters(result)
    return facts


def solver_summary(topic: Topic, facts: dict[str, Any]) -> str:
    """The deterministic explanation, used when Claude's cannot be verified."""
    if topic == "diagnosis":
        return str(facts["solver_summary"])
    name = facts["goal"].split(" ", 1)[1]
    if re.match(r"[A-Z][a-z]", name):
        name = name[0].lower() + name[1:]
    plan = [f"{d['name']} at {d['value']}" for d in facts["decisions"]]
    if not plan:
        text = f"The best plan leaves every decision at zero, for a {name} of {facts['objective_value']}."
    else:
        listed = plan[0] if len(plan) == 1 else ", ".join(plan[:-1]) + f" and {plan[-1]}"
        more = facts.get("more_decisions_not_listed")
        text = (
            f"The best plan gives a {name} of {facts['objective_value']} with {listed}"
            f"{f' (and {more} more)' if more else ''}."
        )
    rates = "objective_change_if_limit_rises_by_one"
    binding = [b for b in facts.get("binding_limits", []) if rates in b]
    if binding:
        top = binding[0]
        text += (
            f" {top['name']} is at its limit; raising it changes {name} by {top[rates]} "
            f"(valid for {top['that_change_holds_while_limit_is']})."
        )
    return text


# ----------------------------------------------------------------------------- grounding

_NUMBER = re.compile(r"(?<![\w.])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


def _numbers(text: str) -> list[tuple[str, float, int]]:
    """(token, value, decimals) for every number written in ``text``."""
    found = []
    for match in _NUMBER.finditer(text):
        token = match.group()
        decimals = len(token.partition(".")[2])
        found.append((token, float(token.replace(",", "")), decimals))
    return found


def _fact_numbers(node: Any, found: set[float]) -> set[float]:
    if isinstance(node, bool):
        return found
    if isinstance(node, int | float):
        found.add(abs(float(node)))
    elif isinstance(node, str):
        found.update(value for _, value, _ in _numbers(node))
    elif isinstance(node, dict):
        for value in node.values():
            _fact_numbers(value, found)
    elif isinstance(node, list):
        for value in node:
            _fact_numbers(value, found)
    return found


def ungrounded_numbers(text: str, facts: dict[str, Any]) -> list[str]:
    """Numbers in ``text`` that are not a rounding of a number in FACTS.

    "16%" is grounded by 15.625 and "3,600" by 3600.0, but "15.63" is not grounded by
    15.6: writing more digits than FACTS has is inventing them. Small whole numbers are
    allowed, since prose counts things ("2 limits") without FACTS saying so.
    """
    known = _fact_numbers(facts, set())
    bad: list[str] = []
    for token, value, decimals in _numbers(text):
        if value.is_integer() and value <= SMALL_INTEGER:
            continue
        if any(abs(round(f, decimals) - value) <= 1e-9 * max(1.0, value) for f in known):
            continue
        bad.append(token)
    return list(dict.fromkeys(bad))


# ------------------------------------------------------------------------------ Claude


_TASKS: dict[Topic, str] = {
    "solution": "Explain this plan.",
    "diagnosis": "Explain why there is no optimal plan, and what would fix it.",
}


def user_message(topic: Topic, facts: dict[str, Any]) -> str:
    body = json.dumps(facts, ensure_ascii=False, indent=1)
    return f"FACTS:\n{body}\n\n{_TASKS[topic]}"


def feedback_message(bad: list[str]) -> str:
    if not bad:
        return "Your explanation was empty. Write it now, following the rules."
    return (
        f"These numbers in your explanation are not in FACTS: {', '.join(bad)}. Rewrite it so "
        "that every number comes from FACTS; make any other point in words."
    )


def _answer_text(reply: LLMReply) -> str:
    try:
        data = json.loads(reply.text)
    except json.JSONDecodeError:
        return ""
    text = data.get("explanation") if isinstance(data, dict) else None
    return " ".join(text.split()) if isinstance(text, str) else ""


async def _ask(
    client: LLMClient, messages: list[dict[str, Any]], settings: Settings, deadline: float
) -> LLMReply:
    reply: LLMReply | None = None
    try:
        async for update in client.stream_json(
            system=load_prompt("explain"),
            messages=messages,
            schema=ANSWER_SCHEMA,
            effort=settings.anthropic_explain_effort,
            max_tokens=MAX_TOKENS,
            deadline=deadline,
        ):
            if isinstance(update, LLMReply):
                reply = update
    except LLMError as exc:
        if exc.code == "refusal":
            raise LLMError("refusal", "The AI declined to explain this result.") from exc
        raise
    if reply is None:  # pragma: no cover - the client always ends with a reply or raises
        raise LLMError("api_error", "The AI returned no answer. Try again.")
    return reply


async def explain_live(
    topic: Topic, facts: dict[str, Any], *, client: LLMClient, settings: Settings
) -> Explanation:
    """Ask Claude, check every number against FACTS, and ask once more if one is not there."""
    started = time.monotonic()
    digest = facts_hash(facts)
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_message(topic, facts)}]
    usage: Counter[str] = Counter()
    bad: list[str] = []
    for attempt in (1, 2):
        reply = await _ask(client, messages, settings, started + TIMEOUT_S)
        usage.update(reply.usage)
        text = _answer_text(reply)
        bad = ungrounded_numbers(text, facts)
        if text and not bad:
            return Explanation(
                topic=topic,
                text=text,
                source="live",
                model=reply.model,
                attempts=attempt,
                elapsed_ms=round((time.monotonic() - started) * 1000),
                facts_hash=digest,
                usage=dict(usage),
            )
        messages += [
            {"role": "assistant", "content": reply.content},
            {"role": "user", "content": feedback_message(bad)},
        ]
    cited = f" ({', '.join(bad)})" if bad else ""
    return Explanation(
        topic=topic,
        text=solver_summary(topic, facts),
        source="solver",
        model=None,
        attempts=2,
        elapsed_ms=round((time.monotonic() - started) * 1000),
        note=(
            f"The AI's explanation cited numbers the solver did not report{cited}, so the "
            "solver's own summary is shown instead."
            if bad
            else "The AI did not return an explanation, so the solver's own summary is shown."
        ),
        facts_hash=digest,
        usage=dict(usage),
    )


# -------------------------------------------------------------------------- recordings


@lru_cache(maxsize=1)
def _index() -> dict[str, ExplanationRecording]:
    index: dict[str, ExplanationRecording] = {}
    for path in sorted(RECORDINGS_DIR.glob("*.json")):
        recording = ExplanationRecording.model_validate_json(path.read_text(encoding="utf-8"))
        index[recording.facts_hash] = recording
    return index


def find_explanation(digest: str) -> ExplanationRecording | None:
    return _index().get(digest)


def has_recorded_explanations() -> bool:
    return bool(_index())


def save_explanation(recording: ExplanationRecording) -> Path:
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    path = RECORDINGS_DIR / f"{recording.example_id}-{recording.facts_hash[:8]}.json"
    path.write_text(recording.model_dump_json(indent=2) + "\n", encoding="utf-8")
    _index.cache_clear()
    return path


def from_recording(recording: ExplanationRecording) -> Explanation:
    return Explanation(
        topic=recording.topic,
        text=recording.text,
        source="recorded",
        model=recording.model,
        attempts=recording.attempts,
        elapsed_ms=recording.elapsed_ms,
        recorded_at=recording.recorded_at,
        facts_hash=recording.facts_hash,
    )
