from __future__ import annotations

import time

from redis.exceptions import RedisError

from app.core.config import settings
from app.services.redis_support import build_client


class RateLimiter:
    """Fixed-window limiter with a process-local fallback.

    Per-instance counting is correct only while the app runs as one instance:
    with two or more, each keeps its own budget and the effective limit
    multiplies by the instance count. Set REDIS_URL again before scaling out.
    """

    def __init__(self) -> None:
        self.client = build_client()
        self._memory: dict[str, tuple[int, int]] = {}

    @property
    def backend(self) -> str:
        return "redis" if self.client is not None else "process"

    def check(self, client_id: str) -> tuple[bool, int]:
        window = settings.rate_limit_window_seconds
        limit = settings.rate_limit_requests
        bucket = int(time.time()) // window

        if self.client is None:
            count, stored_bucket = self._memory.get(client_id, (0, bucket))
            if stored_bucket != bucket:
                count = 0
            count += 1
            self._memory[client_id] = (count, bucket)
            if len(self._memory) > 4096:
                self._memory = {k: v for k, v in self._memory.items() if v[1] == bucket}
            return count <= limit, max(limit - count, 0)

        key = f"ratelimit:{client_id}:{bucket}"
        try:
            count = int(self.client.incr(key))
            if count == 1:
                self.client.expire(key, window)

            remaining = max(limit - count, 0)
            return count <= limit, remaining
        except RedisError:
            return True, limit

    def reset(self) -> None:
        """Drop the in-process window. Tests use this; Redis keys expire on their own."""
        self._memory.clear()

    def retry_after(self) -> int:
        window = settings.rate_limit_window_seconds
        now = int(time.time())
        return max(window - (now % window), 1)
