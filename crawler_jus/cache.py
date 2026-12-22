import json
import os

from redis import asyncio as redis

CACHE_URL = os.getenv("CACHE_URL", "redis://redis:6379/0")
CACHE_TTL = int(os.getenv("CACHE_TTL_SECONDS", "300"))

redis_client = redis.from_url(CACHE_URL, encoding="utf-8", decode_responses=True)


async def get_cache(key: str):
    """Reads a value from the Redis cache.

    Args:
        key (str): Key used to find the value in the cache.

    Returns:
        dict | None: Deserialized value, or None when the key does not exist.
    """
    data = await redis_client.get(key)
    if data:
        return json.loads(data)
    return None


async def set_cache(key: str, value: dict, ttl: int | None = None):
    """Stores a value in the Redis cache with an expiration time.

    Args:
        key (str): Key used to store the value.
        value (dict): Dictionary to be serialized as JSON.
        ttl (int | None): Time to live in seconds. Uses the default TTL when omitted.
    """
    ex = ttl if ttl is not None else CACHE_TTL
    await redis_client.set(key, json.dumps(value, ensure_ascii=False), ex=ex)
