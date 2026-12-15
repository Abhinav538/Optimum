"""``optimum-bench``: run the benchmark suite from the command line.

    optimum-bench run                    # gold models -> solver -> known optimum (no API calls)
    optimum-bench llm                    # formulate every prompt with Claude, then check it
    optimum-bench llm diet knapsack      # only these benchmarks
    optimum-bench llm --record           # also save verified answers as example recordings
    optimum-bench explain --record       # record "Explain this result" for the examples

``llm`` and ``explain`` need ANTHROPIC_API_KEY (backend/.env) and spend API credits. Record
explanations after formulations: an explanation is served only for the exact model (and
numbers) it was written for.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.benchmarks.grading import grade_model
from app.benchmarks.llm_runner import LLMRun, run_problem, served_models, to_recording
from app.benchmarks.registry import BenchmarkProblem, load_problems
from app.config import get_settings
from app.ir.validate import Limits
from app.llm.client import LLMClient, LLMError, get_llm_client
from app.llm.explain import (
    ExplanationRecording,
    build_facts,
    explain_live,
    facts_hash,
    find_explanation,
    save_explanation,
)
from app.llm.replay import recorded_example_ids, save_recording
from app.pipeline import solve_model


def _select(ids: list[str]) -> list[BenchmarkProblem]:
    problems = list(load_problems())
    if not ids:
        return problems
    known = {p.id for p in problems}
    unknown = [i for i in ids if i not in known]
    if unknown:
        sys.exit(f"Unknown benchmark(s): {', '.join(unknown)}. Known: {', '.join(sorted(known))}")
    return [p for p in problems if p.id in ids]


def _table(headers: list[str], rows: list[list[str]]) -> str:
    """A Markdown table (it doubles as the README benchmark table)."""
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]

    def line(cells: list[str]) -> str:
        return "| " + " | ".join(c.ljust(w) for c, w in zip(cells, widths, strict=True)) + " |"

    sep = "|" + "|".join("-" * (w + 2) for w in widths) + "|"
    return "\n".join([line(headers), sep, *(line(r) for r in rows)])


def _fmt(value: float | None) -> str:
    if value is None:
        return "-"
    if float(value).is_integer():
        return f"{value:,.0f}"
    if abs(value) >= 1000:
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{value:.6g}"


def cmd_run(args: argparse.Namespace) -> int:
    rows: list[list[str]] = []
    failures = 0
    for problem in _select(args.ids):
        grade = grade_model(problem, problem.ir)
        failures += not grade.ok
        rows.append(
            [
                problem.id,
                grade.problem_class or "-",
                "-" if grade.variables is None else str(grade.variables),
                "-" if grade.constraints is None else str(grade.constraints),
                grade.status or "invalid",
                _fmt(grade.objective),
                _fmt(problem.expected.objective),
                grade.solver or "-",
                "-" if grade.solve_time_ms is None else f"{grade.solve_time_ms:.0f} ms",
                "pass" if grade.ok else "FAIL",
            ]
        )
    headers = [
        "benchmark",
        "class",
        "vars",
        "cons",
        "status",
        "objective",
        "expected",
        "solver",
        "time",
        "result",
    ]
    print(_table(headers, rows))
    print(f"\n{len(rows) - failures}/{len(rows)} benchmarks reach their known optimum.")
    return 1 if failures else 0


async def _llm(args: argparse.Namespace) -> int:
    settings = get_settings()
    client = get_llm_client(settings)
    if client is None:
        return _no_client()
    problems = _select(args.ids)
    if args.record and not args.force:
        skip = recorded_example_ids()
        problems = [p for p in problems if p.id not in skip]
        if not problems:
            print("Every selected example already has a recording (use --force to redo them).")
            return 0
    print(
        f"Formulating {len(problems)} prompt(s) with {client.model} (effort {settings.anthropic_effort})..."
    )

    gate = asyncio.Semaphore(max(1, args.concurrency))

    async def one(problem: BenchmarkProblem) -> LLMRun:
        async with gate:
            run = await run_problem(problem, client, settings)
            mark = "ok  " if run.ok else "FAIL"
            print(f"  {mark} {problem.id:<24} {run.seconds:5.1f}s  {run.detail}", flush=True)
            return run

    runs = await asyncio.gather(*(one(p) for p in problems))
    rows = [
        [
            run.problem.id,
            "pass" if run.ok else "FAIL",
            _fmt(run.objective),
            _fmt(run.problem.expected.objective),
            str(run.attempts or "-"),
            f"{run.seconds:.0f} s",
            f"{run.usage.get('output_tokens', 0):,}",
        ]
        for run in runs
    ]
    print()
    print(
        _table(
            ["benchmark", "result", "objective", "expected", "attempts", "time", "output tokens"],
            rows,
        )
    )
    passed = sum(r.ok for r in runs)
    print(f"\n{passed}/{len(runs)} formulations reach the known optimum.")

    if args.record:
        for run in runs:
            if run.ok:
                path = save_recording(to_recording(run, client, settings))
                print(f"recorded {run.problem.id} -> {path.name}")
            else:
                print(f"not recorded: {run.problem.id} ({run.detail})")
    if args.json:
        payload: list[dict[str, Any]] = [
            {
                "id": r.problem.id,
                "ok": r.ok,
                "detail": r.detail,
                "objective": r.objective,
                "expected": r.problem.expected.objective,
                "attempts": r.attempts,
                "seconds": round(r.seconds, 1),
                "model": r.model,
                "usage": r.usage,
            }
            for r in runs
        ]
        Path(args.json).write_text(json.dumps(payload, indent=2) + "\n")
    return 0 if passed == len(runs) else 1


def _no_client() -> int:
    print(
        "No Claude client: set ANTHROPIC_API_KEY in backend/.env and DEMO_MODE=false.",
        file=sys.stderr,
    )
    return 2


async def _explain(args: argparse.Namespace) -> int:
    settings = get_settings()
    client: LLMClient | None = get_llm_client(settings)
    if client is None:
        return _no_client()
    limits = Limits(max_variables=settings.max_variables, max_constraints=settings.max_constraints)
    seen: set[str] = set()
    failures = 0
    for problem in _select(args.ids):
        for where, ir in served_models(problem):
            result = solve_model(ir, limits=limits, threads=settings.solver_threads)
            built = build_facts(result)
            label = f"{problem.id} ({where})"
            if built is None:
                print(f"  skip {label}: nothing to explain")
                continue
            topic, facts = built
            digest = facts_hash(facts)
            if digest in seen:
                continue  # the recorded formulation solves to the same facts as the reference
            seen.add(digest)
            if find_explanation(digest) is not None and not args.force:
                print(f"  have {label}: already recorded")
                continue
            try:
                explanation = await explain_live(topic, facts, client=client, settings=settings)
            except LLMError as exc:
                failures += 1
                print(f"  FAIL {label}: {exc.message}")
                continue
            ok = explanation.source == "live"
            failures += not ok
            print(
                f"  {'ok  ' if ok else 'FAIL'} {label} [{topic}, {explanation.attempts} attempt(s)]"
            )
            print(f"       {explanation.note or explanation.text}")
            if args.record and ok and explanation.model is not None:
                path = save_explanation(
                    ExplanationRecording(
                        example_id=problem.id,
                        facts_hash=digest,
                        topic=topic,
                        requested_model=settings.anthropic_model,
                        model=explanation.model,
                        effort=settings.anthropic_explain_effort,
                        recorded_at=datetime.now(UTC).isoformat(timespec="seconds"),
                        attempts=explanation.attempts,
                        elapsed_ms=explanation.elapsed_ms or 0.0,
                        usage=explanation.usage,
                        text=explanation.text,
                        facts=facts,
                    )
                )
                print(f"       recorded -> {path.name}")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="optimum-bench", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="solve the gold models (no API calls)")
    run.add_argument("ids", nargs="*", help="benchmark ids (default: all)")
    llm = sub.add_parser("llm", help="formulate each prompt with Claude and check the result")
    llm.add_argument("ids", nargs="*", help="benchmark ids (default: all)")
    llm.add_argument("--record", action="store_true", help="save verified answers as recordings")
    llm.add_argument("--force", action="store_true", help="with --record: redo existing ones")
    llm.add_argument("--concurrency", type=int, default=3, help="parallel requests (default 3)")
    llm.add_argument("--json", metavar="PATH", help="also write the results as JSON")
    explain = sub.add_parser("explain", help="explain each example's result with Claude")
    explain.add_argument("ids", nargs="*", help="benchmark ids (default: all)")
    explain.add_argument("--record", action="store_true", help="save grounded explanations")
    explain.add_argument("--force", action="store_true", help="redo recorded ones too")
    args = parser.parse_args(argv)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "explain":
        return asyncio.run(_explain(args))
    return asyncio.run(_llm(args))


if __name__ == "__main__":
    raise SystemExit(main())
