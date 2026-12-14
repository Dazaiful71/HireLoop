"""Fixed-window rate limiting: at most `limit` hits per key in each `window` seconds.

With Redis the counters are shared by every API instance (INCR + EXPIRE); without it they live in
this process's memory, which is enough for one server. Used for login attempts and the public
apply/status pages, which anyone on the internet can reach.
"""

import ipaddress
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


# Addresses that belong to our own hosting (proxies, load balancers, Docker networks), never a visitor.
_INTERNAL = [
    ipaddress.ip_network(n)
    for n in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16", "100.64.0.0/10",
        "::1/128", "fc00::/7", "fe80::/10",
    )
]


def _internal(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return True  # garbage is never trusted as a visitor address
    return any(ip in net for net in _INTERNAL)


def client_ip(request: Request) -> str:
    """The visitor's address, for rate limits.

    Behind Nginx or Render every request arrives from a proxy, so request.client is the proxy and
    all visitors would share one limit. Each proxy appends the address it saw to X-Forwarded-For.
    Reading from the right, we skip our own hosting's internal addresses (Render adds a 10.x hop,
    Docker a 172.x one); the first public address is the visitor as our outermost proxy saw them.
    Entries further left were sent by the visitor and can be faked, so they're never used.
    If the whole chain is internal (a LAN install), the address our proxy saw is used."""
    forwarded = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    for addr in reversed(forwarded):
        if not _internal(addr):
            return addr
    if forwarded:
        return forwarded[-1]
    return request.client.host if request.client else "unknown"


def reset() -> None:
    """For tests."""
    with _lock:
        _memory.clear()


def demo_limit(request: Request, action: str, limit: int, window: int = 3600) -> None:
    """In the public demo, strangers share one AI quota: cap the actions that call the AI provider
    (resume uploads, imports, briefs, rescoring) per visitor. Does nothing outside demo mode."""
    if settings.demo_mode:
        enforce(
            f"demo-{action}:{client_ip(request)}",
            limit=limit,
            window=window,
            message="That's the demo's limit for this for now (it keeps the AI free for everyone). Try again later.",
        )
