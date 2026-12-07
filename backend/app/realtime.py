"""WebSocket fan-out: everyone looking at a job's board gets each change instantly."""

import asyncio
from collections import defaultdict

from fastapi import WebSocket


class BoardHub:
    def __init__(self) -> None:
        self._rooms: dict[int, set[WebSocket]] = defaultdict(set)
        self._owners: dict[WebSocket, int] = {}  # socket -> user id, so a deactivated user can be cut off
        self._lock = asyncio.Lock()

    async def join(self, job_id: int, ws: WebSocket, user_id: int | None = None) -> None:
        await ws.accept()
        async with self._lock:
            self._rooms[job_id].add(ws)
            if user_id is not None:
                self._owners[ws] = user_id

    async def leave(self, job_id: int, ws: WebSocket) -> None:
        async with self._lock:
            self._rooms[job_id].discard(ws)
            self._owners.pop(ws, None)
            if not self._rooms[job_id]:
                self._rooms.pop(job_id, None)

    async def broadcast(self, job_id: int, event: dict) -> None:
        async with self._lock:
            sockets = list(self._rooms.get(job_id, ()))
        dead = []
        for ws in sockets:
            try:
                await ws.send_json(event)
            except Exception:
                # A closed browser tab shouldn't break the broadcast for everyone else.
                dead.append(ws)
        for ws in dead:
            await self.leave(job_id, ws)

    async def disconnect_user(self, user_id: int) -> None:
        """Close every board a user has open (used when an admin deactivates them)."""
        async with self._lock:
            sockets = [ws for ws, owner in self._owners.items() if owner == user_id]
        for ws in sockets:
            try:
                await ws.close(code=1008)
            except Exception:
                pass

    def viewers(self, job_id: int) -> int:
        return len(self._rooms.get(job_id, ()))


hub = BoardHub()
