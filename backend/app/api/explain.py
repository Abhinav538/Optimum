"""``POST /api/explain``: a plain-English explanation of a solved model.

The browser sends the model, not numbers: the server solves it again and builds the facts
itself, so an explanation can only ever cite what the solver reported.
"""

from __future__ import annotations

import asyncio
import math
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.formulate import LLMClientDep
from app.api.ratelimit import LLMRateLimiter, client_ip
from app.api.routes import SettingsDep, SolverChoice, limits_from
from app.config import Settings
from app.llm.client import LLMError
from app.llm.explain import (
    Explanation,
    build_facts,
    explain_live,
    facts_hash,
    find_explanation,
    from_recording,
)
from app.pipeline import solve_model

router = APIRouter(prefix="/api")


class ExplainRequest(BaseModel):
    ir: dict[str, Any]
    overrides: dict[str, float] = Field(default_factory=dict, max_length=500)
    solver: SolverChoice = "auto"


def unavailable_reason(settings: Settings) -> str:
    if settings.demo_mode:
        return (
            "This demo only replays recorded explanations, and none matches this exact result "
            "(moving a slider changes it). Reset the sliders, or run the app with an API key."
        )
    return (
        "No recorded explanation matches this result, and no API key is configured. Add "
        "ANTHROPIC_API_KEY to backend/.env and restart the backend to explain any result."
    )


def http_error(exc: LLMError) -> HTTPException:
    if exc.code == "upstream_rate_limited":
        headers = {"Retry-After": str(math.ceil(exc.retry_after))} if exc.retry_after else None
        return HTTPException(status_code=429, detail=exc.message, headers=headers)
    return HTTPException(status_code=504 if exc.code == "timeout" else 502, detail=exc.message)


@router.post("/explain", response_model=Explanation)
async def explain(
    req: ExplainRequest, request: Request, settings: SettingsDep, client: LLMClientDep
) -> Explanation:
    result = await asyncio.to_thread(
        solve_model,
        req.ir,
        overrides=req.overrides,
        solver=req.solver,
        time_limit=settings.default_time_limit_s,
        limits=limits_from(settings),
        threads=settings.solver_threads,
    )
    built = build_facts(result)
    if built is None:
        raise HTTPException(
            status_code=422,
            detail="There is nothing to explain yet: the model has no solution or diagnosis.",
        )
    topic, facts = built
    recording = find_explanation(facts_hash(facts))
    if recording is not None:  # recordings are free and instant, in every mode
        return from_recording(recording)
    if client is None:
        raise HTTPException(status_code=503, detail=unavailable_reason(settings))

    limiter: LLMRateLimiter = request.app.state.llm_limiter
    decision = limiter.check(client_ip(request, trust_proxy=settings.trust_proxy_headers))
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail=decision.message,
            headers={"Retry-After": str(math.ceil(decision.retry_after))},
        )
    try:
        return await explain_live(topic, facts, client=client, settings=settings)
    except LLMError as exc:
        raise http_error(exc) from exc
