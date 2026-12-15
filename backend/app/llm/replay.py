"""Recorded Claude formulations of the example prompts.

Each file in ``recordings/`` holds Claude's answer for one example prompt, captured by
``optimum-bench llm --record`` and checked against the benchmark's known optimum before it
was saved. Recordings are served for exact (whitespace- and case-insensitive) prompt
matches in every mode: the examples are instant, reproducible and free, and they work
without an API key. Editing the prompt by a single word sends it to Claude instead.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.ir.issues import Issue

RECORDINGS_DIR = Path(__file__).parent / "recordings"


class Recording(BaseModel):
    example_id: str
    prompt: str
    requested_model: str
    model: str  # the model that wrote the answer
    effort: str
    recorded_at: str  # ISO 8601, UTC
    attempts: int  # 2 when the first answer failed validation and was repaired
    elapsed_ms: float
    usage: dict[str, int] = Field(default_factory=dict)
    output: dict[str, Any]  # Claude's final answer, exactly as returned
    repaired_issues: list[Issue] = Field(default_factory=list)  # what the repair fixed


def normalize_prompt(text: str) -> str:
    return " ".join(text.split()).casefold()


@lru_cache(maxsize=1)
def _index() -> dict[str, Recording]:
    index: dict[str, Recording] = {}
    for path in sorted(RECORDINGS_DIR.glob("*.json")):
        recording = Recording.model_validate(json.loads(path.read_text(encoding="utf-8")))
        index[normalize_prompt(recording.prompt)] = recording
    return index


def find_recording(prompt: str) -> Recording | None:
    return _index().get(normalize_prompt(prompt))


def recorded_example_ids() -> set[str]:
    return {r.example_id for r in _index().values()}


def save_recording(recording: Recording) -> Path:
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    path = RECORDINGS_DIR / f"{recording.example_id}.json"
    path.write_text(recording.model_dump_json(indent=2) + "\n", encoding="utf-8")
    _index.cache_clear()
    return path
