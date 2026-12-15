"""Live Claude tests: formulate real prompts and check the answers against known optima.

Excluded by default (they spend API credits). Run them with the key in backend/.env:

    pytest -m llm

The rest of the suite hides the key (see conftest.py), so these tests read it from
backend/.env explicitly and skip when there is none.
"""

from __future__ import annotations

import asyncio

import pytest
from dotenv import dotenv_values

from app.benchmarks.llm_runner import run_problem
from app.benchmarks.registry import get_problem
from app.config import BACKEND_DIR, Settings
from app.llm.client import ClaudeClient

pytestmark = pytest.mark.llm


@pytest.fixture(scope="module")
def live_settings() -> Settings:
    key = (dotenv_values(BACKEND_DIR / ".env").get("ANTHROPIC_API_KEY") or "").strip()
    if not key:
        pytest.skip("no ANTHROPIC_API_KEY in backend/.env")
    # Keyword arguments take precedence over the environment, where conftest hid the key.
    return Settings(anthropic_api_key=key, demo_mode=False)


@pytest.mark.parametrize("problem_id", ["product_mix", "missing_labor"])
def test_claude_reaches_the_known_optimum(live_settings: Settings, problem_id: str) -> None:
    problem = get_problem(problem_id)
    run = asyncio.run(run_problem(problem, ClaudeClient(live_settings), live_settings))
    assert run.ok, run.detail
    assert run.result is not None
    if problem.expected.needs_input:
        # The missing number is asked for, never invented.
        asked = [n.param for n in run.result.validation.needs_input]
        assert len(asked) == len(problem.expected.inputs), asked
