"""``POST /api/formulate``: plans, NDJSON streaming, recordings, demo mode and rate limits."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.formulate import llm_client
from app.api.ratelimit import LLMRateLimiter
from app.benchmarks.registry import get_problem
from app.config import Settings, get_settings
from app.llm import replay
from app.llm.replay import Recording, save_recording
from app.main import create_app
from tests.test_llm import FakeLLM, answer_for


@pytest.fixture
def recordings_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(replay, "RECORDINGS_DIR", tmp_path)
    replay._index.cache_clear()
    yield tmp_path
    replay._index.cache_clear()


def make_app(llm: FakeLLM | None, *, demo_mode: bool = False, **settings: Any) -> FastAPI:
    get_settings.cache_clear()
    app = create_app()
    config = Settings(demo_mode=demo_mode, replay_step_delay_ms=0, **settings)
    app.dependency_overrides[get_settings] = lambda: config
    app.dependency_overrides[llm_client] = lambda: llm
    return app


def events(response: Any) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in response.text.splitlines() if line]


def test_live_prompt_streams_ndjson(recordings_dir: Path) -> None:
    problem = get_problem("transportation")
    app = make_app(FakeLLM([answer_for(problem.ir)]))
    with TestClient(app) as client:
        out = events(client.post("/api/formulate", json={"prompt": problem.prompt}))
    assert [e["type"] for e in out] == ["status"] * 5 + ["result"]
    result = out[-1]
    assert result["source"]["kind"] == "live" and result["validation"]["ok"]
    assert "answer" not in result  # internal field, not sent to the browser


def test_recording_is_served_without_calling_claude(recordings_dir: Path) -> None:
    problem = get_problem("product_mix")
    save_recording(
        Recording(
            example_id=problem.id,
            prompt=problem.prompt,
            requested_model="claude-opus-5-5",
            model="claude-opus-5-5",
            effort="high",
            recorded_at="2026-12-10T12:00:00Z",
            attempts=1,
            elapsed_ms=21000,
            usage={"input_tokens": 5000, "output_tokens": 2000},
            output=json.loads(answer_for(problem.ir)),
        )
    )
    llm = FakeLLM([])  # would fail if called
    app = make_app(llm)
    with TestClient(app) as client:
        prompt = "  " + problem.prompt.upper().replace(" ", "   ") + " "
        out = events(client.post("/api/formulate", json={"prompt": prompt}))
        assert client.get("/api/examples").json()[0]["recorded"] is True
    result = out[-1]
    assert (
        result["source"]["kind"] == "recorded" and result["source"]["example_id"] == "product_mix"
    )
    assert result["source"]["recorded_at"] == "2026-12-10T12:00:00Z"
    assert llm.calls == []


def test_example_without_recording_falls_back_to_the_reference_model(
    recordings_dir: Path,
) -> None:
    problem = get_problem("transportation")
    with TestClient(make_app(None)) as client:
        out = events(client.post("/api/formulate", json={"prompt": problem.prompt}))
    result = out[-1]
    assert result["source"]["kind"] == "gold" and result["ir"] == problem.ir
    assert result["notes"]


@pytest.mark.parametrize(("demo", "needle"), [(True, "Demo mode"), (False, "ANTHROPIC_API_KEY")])
def test_free_form_prompt_without_claude_is_refused_clearly(
    recordings_dir: Path, demo: bool, needle: str
) -> None:
    with TestClient(make_app(None, demo_mode=demo)) as client:
        response = client.post("/api/formulate", json={"prompt": "Plan my bakery"})
    assert response.status_code == 503
    assert needle in response.json()["detail"]


def test_prompt_size_is_checked(recordings_dir: Path) -> None:
    with TestClient(make_app(FakeLLM([]), max_prompt_chars=50)) as client:
        assert client.post("/api/formulate", json={"prompt": "   "}).status_code == 422
        too_long = client.post("/api/formulate", json={"prompt": "x" * 51})
    assert too_long.status_code == 422 and "limit is 50" in too_long.json()["detail"]


def test_live_calls_are_rate_limited_but_recordings_are_not(recordings_dir: Path) -> None:
    problem = get_problem("transportation")
    llm = FakeLLM([answer_for(problem.ir)])
    app = make_app(llm)
    app.state.llm_limiter = LLMRateLimiter(per_minute=1, per_day=10, global_per_minute=10)
    with TestClient(app) as client:
        events(client.post("/api/formulate", json={"prompt": "Ship cases from two plants"}))
        limited = client.post("/api/formulate", json={"prompt": "Ship cases from two plants"})
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) > 0
        assert "example prompts still work" in limited.json()["detail"]
        # Example prompts never reach Claude here (gold fallback when not recorded).
        app.dependency_overrides[llm_client] = lambda: None
        events(client.post("/api/formulate", json={"prompt": problem.prompt}))


def test_rate_limiter_windows() -> None:
    now = [1000.0]
    limiter = LLMRateLimiter(per_minute=2, per_day=3, global_per_minute=100, clock=lambda: now[0])
    assert limiter.check("a").allowed and limiter.check("a").allowed
    blocked = limiter.check("a")
    assert not blocked.allowed and 0 < blocked.retry_after <= 60
    assert limiter.check("b").allowed  # per client
    now[0] += 61
    assert limiter.check("a").allowed
    now[0] += 61
    day = limiter.check("a")
    assert not day.allowed and "today" in day.message and day.retry_after > 3600


def test_heartbeat_pings_while_waiting_and_stops_the_producer() -> None:
    import asyncio

    from app.api.formulate import with_heartbeat
    from app.llm.formulate import status

    stopped: list[bool] = []

    async def slow() -> Any:
        try:
            yield status("read")
            await asyncio.sleep(0.05)
            yield status("validate")
            await asyncio.sleep(10)
        finally:
            stopped.append(True)

    async def run() -> list[str]:
        seen: list[str] = []
        async for event in with_heartbeat(slow(), every_s=0.02):
            seen.append(event.type if event.type == "ping" else event.step)  # type: ignore[union-attr]
            if seen.count("validate") and seen[-1] == "ping":
                break  # like a client disconnecting mid-stream
        return seen

    seen = asyncio.run(run())
    assert seen[0] == "read" and "ping" in seen and "validate" in seen
    assert stopped == [True]
