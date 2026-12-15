"""In-memory sliding-window rate limits for the endpoints that call Claude.

Limits are per client IP (per minute and per day) plus one global per-minute cap, so a
public demo cannot run up the API bill. State lives in the process: with several
workers or instances, each enforces its own share (use a shared store such as Redis if
that matters for a deployment).
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass

from starlette.requests import Request

MAX_TRACKED_CLIENTS = 50_000


class SlidingWindow:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit = limit
        self.window_s = window_s
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    def _recent(self, key: str, now: float) -> deque[float]:
        hits = self._hits.get(key)
        if hits is None:
            hits = deque()
            self._hits[key] = hits
            if len(self._hits) > MAX_TRACKED_CLIENTS:
                self._hits.popitem(last=False)  # forget the least recently seen client
        else:
            self._hits.move_to_end(key)
        while hits and hits[0] <= now - self.window_s:
            hits.popleft()
        return hits

    def wait_time(self, key: str, now: float) -> float:
        """Seconds until ``key`` may make another call (0 if it may call now)."""
        hits = self._recent(key, now)
        if len(hits) < self.limit:
            return 0.0
        return hits[0] + self.window_s - now

    def record(self, key: str, now: float) -> None:
        self._recent(key, now).append(now)


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    retry_after: float = 0.0
    message: str = ""


class LLMRateLimiter:
    def __init__(
        self,
        *,
        per_minute: int,
        per_day: int,
        global_per_minute: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._minute = SlidingWindow(per_minute, 60.0)
        self._day = SlidingWindow(per_day, 86_400.0)
        self._global = SlidingWindow(global_per_minute, 60.0)
        self._clock = clock
        self._lock = threading.Lock()

    def check(self, client: str) -> RateDecision:
        """Count one Claude call for ``client``, unless a limit is already reached."""
        with self._lock:
            now = self._clock()
            waits = [
                (self._global.wait_time("*", now), "The demo is busy right now"),
                (self._day.wait_time(client, now), "You've reached today's limit for new prompts"),
                (self._minute.wait_time(client, now), "Too many new prompts in a minute"),
            ]
            blocked = [(wait, why) for wait, why in waits if wait > 0]
            if blocked:
                wait, why = max(blocked)
                return RateDecision(
                    allowed=False,
                    retry_after=wait,
                    message=f"{why}. Try again in {_duration(wait)}; the example prompts "
                    "still work in the meantime.",
                )
            self._global.record("*", now)
            self._day.record(client, now)
            self._minute.record(client, now)
            return RateDecision(allowed=True)


def _duration(seconds: float) -> str:
    seconds = max(1, math.ceil(seconds))
    if seconds < 90:
        return f"{seconds} seconds"
    minutes = math.ceil(seconds / 60)
    if minutes < 90:
        return f"{minutes} minutes"
    return f"{math.ceil(minutes / 60)} hours"


def client_ip(request: Request, *, trust_proxy: bool) -> str:
    """The caller's IP. Behind one trusted proxy, the address that proxy appended."""
    if trust_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"
