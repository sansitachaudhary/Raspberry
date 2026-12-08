"""Simple in-memory rate limiting for login and registration.

Each key (for example "login-ip:10.0.0.5") keeps the times of its recent hits.
Hits older than the window are dropped, so the limit is "N hits in the last W seconds".

Limits live in this process's memory: they reset when the server restarts, and each
uvicorn worker counts separately. That is enough for one server; several servers
would need a shared store such as Redis.
"""
import math
import threading
import time
from collections import deque

from fastapi import HTTPException, Request, status

from app.core.config import settings


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()   # FastAPI runs sync routes in several threads

    def _recent(self, key: str, window: int, now: float) -> deque[float]:
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - window:
            hits.popleft()
        return hits

    def check(self, key: str, limit: int, window: int) -> None:
        """Raise 429 if `key` already has `limit` hits in the last `window` seconds."""
        if not settings.RATE_LIMIT_ENABLED:
            return
        now = time.monotonic()
        with self._lock:
            hits = self._recent(key, window, now)
            if len(hits) >= limit:
                wait = max(1, math.ceil(hits[0] + window - now))
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    f"Too many attempts. Try again in {wait}s",
                    headers={"Retry-After": str(wait)},
                )
            if not hits:
                del self._hits[key]   # don't keep empty entries around forever

    def record(self, key: str, window: int) -> None:
        """Count one hit for `key`."""
        if not settings.RATE_LIMIT_ENABLED:
            return
        now = time.monotonic()
        with self._lock:
            self._recent(key, window, now).append(now)

    def hit(self, key: str, limit: int, window: int) -> None:
        """Check, then count: for limits on every request."""
        self.check(key, limit, window)
        self.record(key, window)

    def clear(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def reset(self) -> None:
        """Forget everything (used by tests)."""
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"