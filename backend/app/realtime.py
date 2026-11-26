"""WebSocket fan-out: everyone looking at a job's board gets each change instantly."""

import asyncio
from collections import defaultdict

from fastapi import WebSocket


class BoardHub:
    def __init__(self) -> None:
        self._rooms: dict[int, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def join(self, job_id: int, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._rooms[job_id].add(ws)

    async def leave(self, job_id: int, ws: WebSocket) -> None:
        async with self._lock:
            self._rooms[job_id].discard(ws)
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

    def viewers(self, job_id: int) -> int:
        return len(self._rooms.get(job_id, ()))


hub = BoardHub()
