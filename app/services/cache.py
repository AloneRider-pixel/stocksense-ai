from __future__ import annotations

import json
import time
from typing import Any

from redis.exceptions import RedisError

from app.core.config import settings
from app.services.redis_support import build_client


class PredictionCache:
    """Cache with a process-local fallback.

    With no REDIS_URL the cache lives in this process. That is correct while the
    app runs as a single instance and stops being shared state the moment a
    second instance exists, at which point REDIS_URL should be set again.
    """

    def __init__(self) -> None:
        self.client = build_client()
        self._memory: dict[str, tuple[float, str]] = {}

    @property
    def backend(self) -> str:
        return "redis" if self.client is not None else "process"

    def get(self, key: str) -> dict[str, Any] | None:
        if self.client is None:
            entry = self._memory.get(key)
            if entry is None:
                return None
            expires_at, payload = entry
            if time.time() >= expires_at:
                self._memory.pop(key, None)
                return None
            try:
                return json.loads(payload)
            except ValueError:
                return None
        try:
            value = self.client.get(key)
            return json.loads(value) if value else None
        except (RedisError, ValueError):
            return None

    def set(self, key: str, value: dict[str, Any]) -> bool:
        payload = json.dumps(value, default=str)
        if self.client is None:
            self._prune()
            self._memory[key] = (time.time() + settings.cache_ttl_seconds, payload)
            return True
        try:
            self.client.setex(key, settings.cache_ttl_seconds, payload)
            return True
        except RedisError:
            return False

    def ping(self) -> bool:
        if self.client is None:
            return True
        self.client.ping()
        return True

    def _prune(self) -> None:
        if len(self._memory) < 1024:
            return
        now = time.time()
        for key in [k for k, (expires_at, _) in self._memory.items() if expires_at <= now]:
            self._memory.pop(key, None)
