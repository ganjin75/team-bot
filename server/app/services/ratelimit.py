"""Lightweight rate limiter backed by Redis with thread-safe in-memory fallback."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from redis.exceptions import RedisError

from app.redis_client import redis_coordinator

_lock = threading.Lock()
_memory_buckets: dict[str, deque[float]] = defaultdict(deque)


def check_rate_limit(key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
    """Return (allowed, retry_after_seconds).

    If limit <= 0, rate limiting is disabled and all requests are allowed.
    """
    if limit <= 0:
        return True, 0

    client = redis_coordinator._get_client()
    if client is not None:
        redis_key = f"rl:{key}"
        try:
            pipe = client.pipeline()
            pipe.incr(redis_key)
            pipe.ttl(redis_key)
            count, ttl = pipe.execute()
            if int(count) == 1 or int(ttl) < 0:
                client.expire(redis_key, window_seconds)
                ttl = window_seconds
            if int(count) > limit:
                return False, max(1, int(ttl))
            return True, 0
        except RedisError:
            pass

    now = time.monotonic()
    cutoff = now - window_seconds
    with _lock:
        bucket = _memory_buckets[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
            return False, retry_after
        bucket.append(now)
        return True, 0


def reset_memory_limits() -> None:
    """Clear in-memory rate-limit buckets (intended for unit tests)."""
    with _lock:
        _memory_buckets.clear()
