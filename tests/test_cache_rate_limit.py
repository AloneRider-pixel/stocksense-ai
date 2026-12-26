from __future__ import annotations

import fakeredis
import pytest
from redis.exceptions import RedisError

from app.core.config import settings
from app.services.cache import PredictionCache
from app.services.rate_limit import RateLimiter


class _BrokenClient:
    """Stands in for a Redis endpoint that is configured but not answering."""

    def get(self, *_args, **_kwargs):
        raise RedisError("down")

    def setex(self, *_args, **_kwargs):
        raise RedisError("down")

    def incr(self, *_args, **_kwargs):
        raise RedisError("down")

    def expire(self, *_args, **_kwargs):
        raise RedisError("down")

    def ping(self):
        raise RedisError("down")


def make_cache():
    cache = PredictionCache()
    cache.client = fakeredis.FakeStrictRedis(decode_responses=True)
    return cache


def make_limiter():
    limiter = RateLimiter()
    limiter.client = fakeredis.FakeStrictRedis(decode_responses=True)
    return limiter


def test_cache_round_trip():
    cache = make_cache()

    assert cache.set("key", {"value": 1}) is True
    assert cache.get("key") == {"value": 1}


def test_cache_miss_returns_none():
    assert make_cache().get("absent") is None


def test_cache_uses_redis_when_a_url_is_configured(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "rediss://cache.example.com:6380/0")

    assert PredictionCache().backend == "redis"


def test_cache_falls_back_to_the_process_without_a_url(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "")
    cache = PredictionCache()

    assert cache.backend == "process"
    assert cache.set("key", {"value": 1}) is True
    assert cache.get("key") == {"value": 1}


def test_process_cache_expires_on_its_ttl(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "")
    monkeypatch.setattr(settings, "cache_ttl_seconds", 0)
    cache = PredictionCache()

    assert cache.set("key", {"value": 1}) is True
    assert cache.get("key") is None


def test_cache_degrades_when_redis_is_configured_but_unreachable(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "rediss://cache.example.com:6380/0")
    cache = PredictionCache()
    cache.client = _BrokenClient()

    assert cache.get("key") is None
    assert cache.set("key", {"value": 1}) is False


def test_rate_limiter_allows_within_limit():
    limiter = make_limiter()

    allowed, remaining = limiter.check("client-1")

    assert allowed is True
    assert remaining == settings.rate_limit_requests - 1


def test_rate_limiter_blocks_after_limit(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_requests", 2)
    limiter = make_limiter()

    assert limiter.check("client-2")[0] is True
    assert limiter.check("client-2")[0] is True
    allowed, remaining = limiter.check("client-2")

    assert allowed is False
    assert remaining == 0
    assert limiter.retry_after() >= 1


def test_process_rate_limiter_still_blocks_after_limit(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "")
    monkeypatch.setattr(settings, "rate_limit_requests", 2)
    limiter = RateLimiter()

    assert limiter.backend == "process"
    assert limiter.check("client-4")[0] is True
    assert limiter.check("client-4")[0] is True
    assert limiter.check("client-4") == (False, 0)


def test_process_rate_limiter_resets_in_the_next_window(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "")
    monkeypatch.setattr(settings, "rate_limit_requests", 1)
    monkeypatch.setattr(settings, "rate_limit_window_seconds", 1)
    limiter = RateLimiter()

    assert limiter.check("client-5")[0] is True
    assert limiter.check("client-5")[0] is False

    # A new window starts: the same client gets a fresh budget.
    import time as _time

    _time.sleep(1.05)
    assert limiter.check("client-5")[0] is True


def test_rate_limiter_degrades_when_redis_is_configured_but_unreachable(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "rediss://cache.example.com:6380/0")
    limiter = RateLimiter()
    limiter.client = _BrokenClient()

    allowed, remaining = limiter.check("client-3")

    assert allowed is True
    assert remaining == settings.rate_limit_requests


def test_retry_after_is_at_least_one_second():
    assert make_limiter().retry_after() >= 1
