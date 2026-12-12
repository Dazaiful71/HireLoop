"""Board events, delivered to every WebSocket viewer no matter which server they are connected to.

Without Redis (local dev, tests, a single server) an event goes straight to this process's
WebSocket hub. With Redis, every event is published on one pub/sub channel and every API instance
runs a listener that forwards it to its own viewers. That is what lets the app run on more than
one server, and it is also how the background parsing worker (a separate process with no
WebSockets) gets its "parsing finished" updates onto the board.
"""

import asyncio
import json
import logging

from .config import settings
from .realtime import hub

log = logging.getLogger(__name__)

CHANNEL = "hireloop:board-events"
_DISCONNECT = "_disconnect_user"  # control message, never sent to browsers

_async_redis = None
_sync_redis = None


def _redis_async():
    global _async_redis
    if _async_redis is None:
        import redis.asyncio as aioredis

        _async_redis = aioredis.from_url(settings.redis_url)
    return _async_redis


def _redis_sync():
    global _sync_redis
    if _sync_redis is None:
        import redis

        _sync_redis = redis.Redis.from_url(settings.redis_url)
    return _sync_redis


def _envelope(job_id: int | None, event: dict) -> str:
    return json.dumps({"job_id": job_id, "event": event})


async def publish(job_id: int, event: dict) -> None:
    """Send an event to everyone viewing this job's board (from API request handlers)."""
    if settings.redis_url:
        await _redis_async().publish(CHANNEL, _envelope(job_id, event))
    else:
        await hub.broadcast(job_id, event)


def publish_from_worker(job_id: int, event: dict) -> None:
    """Same as publish(), for the background worker, which is synchronous and has no hub."""
    _redis_sync().publish(CHANNEL, _envelope(job_id, event))


async def disconnect_user(user_id: int) -> None:
    """Close every board a deactivated user has open, on every server."""
    if settings.redis_url:
        await _redis_async().publish(CHANNEL, _envelope(None, {"type": _DISCONNECT, "user_id": user_id}))
    else:
        await hub.disconnect_user(user_id)


async def dispatch(raw: str | bytes) -> None:
    """Deliver one message received from Redis to this server's viewers."""
    try:
        message = json.loads(raw)
        event = message["event"]
    except (ValueError, KeyError, TypeError):
        log.warning("Ignoring malformed board event: %r", raw)
        return
    if event.get("type") == _DISCONNECT:
        await hub.disconnect_user(int(event["user_id"]))
    elif message.get("job_id") is not None:
        await hub.broadcast(int(message["job_id"]), event)


async def listen_forever() -> None:
    """Background task started with the app: forward Redis events to local WebSockets.
    Reconnects with backoff, so a Redis restart doesn't permanently stop live updates."""
    delay = 1
    while True:
        try:
            pubsub = _redis_async().pubsub()
            await pubsub.subscribe(CHANNEL)
            delay = 1
            async for message in pubsub.listen():
                if message.get("type") == "message":
                    await dispatch(message["data"])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # connection dropped, Redis restarting, ...
            log.warning("Board event listener lost Redis (%s); retrying in %ss", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)
