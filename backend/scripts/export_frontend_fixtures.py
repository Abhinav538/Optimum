"""Write real API responses into the frontend's test fixtures.

The frontend tests render these payloads, so the TypeScript types are checked against what
the backend actually returns. Re-run after changing a response model:

    python scripts/export_frontend_fixtures.py

The script never calls Claude: it clears the API key before the app starts, so the
formulation stream comes from a recording or from the benchmark's reference model.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

os.environ["ANTHROPIC_API_KEY"] = ""  # environment variables win over backend/.env
os.environ["REPLAY_STEP_DELAY_MS"] = "0"

from fastapi.testclient import TestClient

from app.benchmarks.registry import get_problem
from app.main import create_app

OUT = Path(__file__).resolve().parents[2] / "frontend" / "src" / "test" / "fixtures"


def write(name: str, payload: Any) -> None:
    (OUT / name).write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")


def solve(client: TestClient, ir: dict[str, Any], prompt: str | None) -> dict[str, Any]:
    response = client.post("/api/solve", json={"ir": ir, "source_text": prompt})
    response.raise_for_status()
    result: dict[str, Any] = response.json()
    if result.get("solution"):
        result["solution"]["solve_time_ms"] = 12.0  # keep the fixture stable across runs
    return result


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app()) as client:
        product_mix = get_problem("product_mix")
        write("product_mix_result.json", solve(client, product_mix.ir, product_mix.prompt))
        write("product_mix_example.json", client.get("/api/examples/product_mix").json())

        transport = get_problem("transportation")
        write("transportation_result.json", solve(client, transport.ir, None))

        # A model waiting for a number the description left out (labor hours).
        missing = get_problem("missing_labor")
        write("missing_labor_result.json", solve(client, missing.ir, missing.prompt))

        # Models without an optimum: the diagnosis panel renders these.
        for name in ("infeasible_production", "unbounded_promotion"):
            problem = get_problem(name)
            write(f"{name}_result.json", solve(client, problem.ir, problem.prompt))

        # The formulation stream for the reference prompt, one event per array item.
        with client.stream("POST", "/api/formulate", json={"prompt": product_mix.prompt}) as r:
            r.raise_for_status()
            events = [json.loads(line) for line in r.iter_lines() if line.strip()]
        write("product_mix_formulate.json", [e for e in events if e["type"] != "ping"])
    print(f"wrote fixtures to {OUT}")


if __name__ == "__main__":
    main()
