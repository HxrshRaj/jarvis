"""Sliding-window rate limits: shared through Redis when REDIS_URL is set, otherwise per process."""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import defaultdict, deque

log = logging.getLogger("jarvis.ratelimit")


class RateLimiter:
    """In-process limiter."""

    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()
        self.calls = 0

    def allow(self, key: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        with self.lock:
            self.calls += 1
            if self.calls % 10_000 == 0:  # forget idle clients, so memory does not grow with every address ever seen
                for k in [k for k, q in self.hits.items() if not q or q[-1] < now - window]:
                    del self.hits[k]
            q = self.hits[key]
            while q and q[0] < now - window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


class RedisRateLimiter:
    """Same window in a Redis sorted set, updated atomically. Uses the Redis clock, so replicas agree on the time.

    If Redis is unreachable the in-process limiter takes over for 30 s: an outage must neither lock everyone out nor
    switch protection off.
    """

    SCRIPT = """
    local t = redis.call('TIME'); local now = t[1] * 1000 + math.floor(t[2] / 1000); local window = tonumber(ARGV[2])
    redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
    if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then return 0 end
    redis.call('ZADD', KEYS[1], now, ARGV[3]); redis.call('PEXPIRE', KEYS[1], window)
    return 1
    """

    def __init__(self, client):
        self.client, self.local, self.retry_at = client, RateLimiter(), 0.0

    def allow(self, key: str, limit: int, window: float = 60.0) -> bool:
        if time.monotonic() >= self.retry_at:
            try:
                return bool(self.client.eval(self.SCRIPT, 1, f"jarvis:rl:{key}", limit, int(window * 1000), uuid.uuid4().hex))
            except Exception as e:
                log.warning("Redis rate limiter unavailable (%s); using in-process limits for 30 s", type(e).__name__)
                self.retry_at = time.monotonic() + 30
        return self.local.allow(key, limit, window)


def make_limiter(redis_url: str):
    if not redis_url:
        return RateLimiter()
    import redis

    return RedisRateLimiter(redis.Redis.from_url(redis_url, socket_timeout=1, socket_connect_timeout=2))
