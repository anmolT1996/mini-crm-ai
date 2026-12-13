import json
from typing import Any

import redis

from app.config import get_settings

_redis_client: redis.Redis | None = None
PIPELINE_CACHE_KEY = "crm:pipeline:summary"


def get_redis() -> redis.Redis:
    """Return a shared Redis client (supports memory:// via fakeredis for local mode)."""
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        if settings.redis_url.startswith("memory://"):
            import fakeredis

            _redis_client = fakeredis.FakeRedis(decode_responses=True)
        else:
            _redis_client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    return _redis_client


def get_cached_pipeline(client: redis.Redis) -> dict[str, Any] | None:
    raw = client.get(PIPELINE_CACHE_KEY)
    return json.loads(raw) if raw else None


def set_cached_pipeline(client: redis.Redis, payload: dict[str, Any], ttl_seconds: int) -> None:
    client.setex(PIPELINE_CACHE_KEY, ttl_seconds, json.dumps(payload, default=str))


def invalidate_pipeline_cache(client: redis.Redis) -> None:
    client.delete(PIPELINE_CACHE_KEY)
