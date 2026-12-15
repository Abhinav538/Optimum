"""FastAPI application factory.

Run locally with ``uvicorn app.main:app --reload`` from the ``backend`` folder.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.api.benchmarks import router as benchmarks_router
from app.api.explain import router as explain_router
from app.api.export import router as export_router
from app.api.formulate import router as formulate_router
from app.api.middleware import BodySizeLimitMiddleware
from app.api.ratelimit import LLMRateLimiter
from app.api.routes import router
from app.config import get_settings

log = logging.getLogger("optimum")


def _warm_up() -> None:
    """Load Pyomo's HiGHS plugin once so the first user request is fast."""
    from app.benchmarks.registry import get_problem
    from app.pipeline import solve_model

    try:
        solve_model(get_problem("product_mix").ir, analyses=False)
    except Exception:  # pragma: no cover - warm-up must never block startup
        log.exception("Warm-up solve failed")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    _warm_up()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    app = FastAPI(
        title="Optimum API",
        version=__version__,
        description="Natural language -> typed model IR -> Pyomo/HiGHS -> explained results.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        max_age=600,
    )
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.state.llm_limiter = LLMRateLimiter(
        per_minute=settings.rate_limit_per_minute,
        per_day=settings.rate_limit_per_day,
        global_per_minute=settings.rate_limit_global_per_minute,
    )
    app.include_router(router)
    app.include_router(formulate_router)
    app.include_router(explain_router)
    app.include_router(export_router)
    app.include_router(benchmarks_router)

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("Unhandled error", exc_info=exc)
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    return app


app = create_app()
