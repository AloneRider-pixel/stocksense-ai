from __future__ import annotations

from redis import Redis

from app.core.config import settings


def redis_configured() -> bool:
    """True when a Redis URL is set. Redis is optional: nothing requires it."""
    return bool((settings.redis_url or "").strip())


def build_client() -> Redis | None:
    """A Redis client when a URL is configured, otherwise None.

    Every caller has a process-local path for the None case, so the app runs on
    a single free instance with no Redis service at all.
    """
    if not redis_configured():
        return None
    return Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=0.25,
        socket_timeout=0.25,
    )
