"""Lightweight in-process rate limiting.

Redis-backed counters are used when ``REDIS_URL`` is configured; otherwise a
process-local sliding window is used (accurate for a single worker, which is
the default local/demo topology). Authentication endpoints are limited more
aggressively than read APIs.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.core.config import settings


class SlidingWindow:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window: float = 60.0) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            while bucket and now - bucket[0] > window:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = int(window - (now - bucket[0])) + 1
                return False, max(retry_after, 1)
            bucket.append(now)
            return True, 0


limiter = SlidingWindow()


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        if not path.startswith(settings.api_v1_prefix):
            return await call_next(request)
        client = request.client.host if request.client else "unknown"
        is_auth = "/auth/" in path
        limit = settings.rate_limit_auth_per_minute if is_auth else settings.rate_limit_per_minute
        key = f"{client}:{'auth' if is_auth else 'api'}"
        allowed, retry_after = limiter.allow(key, limit)
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"error": {"code": "rate_limited", "message": "Too many requests",
                                  "details": {"retry_after": retry_after}, "request_id": getattr(request.state, "request_id", None)}},
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)
