"""In-process WebSocket connection manager.

Tracks live connections per user (multiple tabs supported), routes events to
specific users and conversation participants, and cleans up stale sockets. State
is intentionally in-process: real-time broadcasting across multiple worker
processes would require a shared broker (e.g. Redis Pub/Sub), which is NOT
implemented. The public API is designed so a broker can slot in later.
"""

import asyncio
import json
import logging
import uuid
from collections import defaultdict

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self) -> None:
        # user_id -> set of live sockets (one user may have several tabs)
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, user_id: uuid.UUID, websocket: WebSocket) -> None:
        await websocket.accept()
        key = str(user_id)
        async with self._lock:
            self._connections[key].add(websocket)

    async def disconnect(self, user_id: uuid.UUID, websocket: WebSocket) -> bool:
        """Remove a socket. Returns True when this was the user's last connection."""
        key = str(user_id)
        async with self._lock:
            self._connections.get(key, set()).discard(websocket)
            if not self._connections.get(key):
                self._connections.pop(key, None)
                return True
        return False

    def is_online(self, user_id: uuid.UUID) -> bool:
        return bool(self._connections.get(str(user_id)))

    def online_user_ids(self) -> set[str]:
        return set(self._connections.keys())

    async def send_to_user(self, user_id: uuid.UUID, payload: dict) -> int:
        """Send to every socket for one user. Returns how many sends succeeded."""
        sockets = list(self._connections.get(str(user_id), set()))
        return await self._broadcast(sockets, payload)

    async def send_to_users(self, user_ids: list[uuid.UUID], payload: dict) -> int:
        total = 0
        for uid in user_ids:
            total += await self.send_to_user(uid, payload)
        return total

    async def _broadcast(self, sockets: list[WebSocket], payload: dict) -> int:
        """Send JSON to each socket. A dead socket is dropped without affecting others."""
        sent = 0
        text = json.dumps(payload, default=str)
        for ws in sockets:
            try:
                await ws.send_text(text)
                sent += 1
            except Exception:  # noqa: BLE001 - a broken socket must not break the loop
                await self._drop_socket(ws)
        return sent

    async def _drop_socket(self, websocket: WebSocket) -> None:
        async with self._lock:
            for key, sockets in list(self._connections.items()):
                sockets.discard(websocket)
                if not sockets:
                    self._connections.pop(key, None)

    async def close_all(self) -> None:
        """Close every connection on shutdown."""
        async with self._lock:
            all_sockets = [ws for sockets in self._connections.values() for ws in sockets]
            self._connections.clear()
        for ws in all_sockets:
            try:
                await ws.close(code=1001)
            except Exception:  # noqa: BLE001
                pass


manager = ConnectionManager()
