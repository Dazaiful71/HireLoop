"""Fixed-window rate limiting: at most `limit` hits per key in each `window` seconds.

With Redis the counters are shared by every API instance (INCR + EXPIRE); without it they live in
this process's memory, which is enough for one server. Used for login attempts and the public
apply/status pages, which anyone on the internet can reach.
"""

import threading
import time

from fastapi import HTTPException, Request

from .config import settings

_lock = threading.Lock()
_memory: dict[str, tuple[int, float]] = {}  # key -> (count, window ends at)
_redis = None


def _redis_client():
    global _redis
    if _redis is None:
        import redis

        _redis = redis.Redis.from_url(settings.redis_url)
    return _redis


def hit(key: str, limit: int, window: int) -> int | None:
    """Count one hit. Returns None if allowed, else the seconds until the window resets."""
    if settings.redis_url:
        try:
            r = _redis_client()
            name = f"hireloop:rl:{key}"
            count = r.incr(name)
            if count == 1:
                r.expire(name, window)
            if count > limit:
                return max(int(r.ttl(name)), 1)
            return None
        except Exception:
            pass  # Redis unavailable: fall back to this process's memory rather than blocking everyone
    now = time.monotonic()
    with _lock:
        count, ends = _memory.get(key, (0, now + window))
        if now >= ends:
            count, ends = 0, now + window
        count += 1
        _memory[key] = (count, ends)
        if count > limit:
            return max(int(ends - now), 1)
    return None


def enforce(key: str, limit: int, window: int, message: str = "Too many attempts. Please try again later.") -> None:
    retry_after = hit(key, limit, window)
    if retry_after is not None:
        raise HTTPException(status_code=429, detail=message, headers={"Retry-After": str(retry_after)})


def client_ip(request: Request) -> str:
    """The visitor's address, for rate limits.

    Behind Nginx or Render every request arrives from the proxy, so request.client is the proxy and
    all visitors would share one limit. Each proxy appends the address it saw to X-Forwarded-For, so
    we take the entry added by our own proxy, counted from the right (TRUSTED_PROXY_HOPS, default 1).
    The leftmost entries are whatever the visitor sent and can be faked, so they're never used."""
    hops = settings.trusted_proxy_hops
    forwarded = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    if hops > 0 and len(forwarded) >= hops:
        return forwarded[-hops]
    return request.client.host if request.client else "unknown"


def reset() -> None:
    """For tests."""
    with _lock:
        _memory.clear()
