"""Runtime settings, read from environment variables and ``backend/.env``."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    # --- Claude -------------------------------------------------------------
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: Effort = "high"  # NL -> IR formulation
    anthropic_explain_effort: Effort = "low"  # short grounded explanations
    anthropic_timeout_s: float = 180.0  # longest wait between streamed chunks
    anthropic_fallbacks: bool = True  # server-side refusal fallback (beta)
    llm_max_tokens: int = 32_000  # thinking + JSON; large models with many data entries need room
    formulate_timeout_s: float = 300.0  # whole formulation, including one repair attempt

    # --- behaviour ------------------------------------------------------------
    demo_mode: bool = False  # never call the API; only the example prompts work (recorded)
    replay_step_delay_ms: int = 120  # pacing of the progress steps when replaying a recording
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # --- limits ---------------------------------------------------------------
    default_time_limit_s: float = 10.0
    max_time_limit_s: float = 30.0
    max_variables: int = 5000
    max_constraints: int = 5000
    max_request_bytes: int = 512_000
    max_prompt_chars: int = 4000
    rate_limit_per_minute: int = 6  # Claude calls per client IP (recordings don't count)
    rate_limit_per_day: int = 150
    rate_limit_global_per_minute: int = 30  # Claude calls across all clients
    trust_proxy_headers: bool = False  # honour X-Forwarded-For (behind Render/Fly proxies)
    solver_threads: int = 4  # one HiGHS thread pool per process (see DEFAULT_THREADS)
    log_level: str = "INFO"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def llm_configured(self) -> bool:
        return bool(self.anthropic_api_key and self.anthropic_api_key.get_secret_value().strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
