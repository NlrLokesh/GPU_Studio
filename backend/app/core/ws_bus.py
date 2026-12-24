"""In-process WebSocket telemetry event bus."""

from __future__ import annotations

from collections import deque
from typing import Any

from fastapi import WebSocket

from app.core.contracts import TelemetryEvent, TelemetryEventType
from app.db.database import utc_now_iso


class TelemetryBus:
    """Broadcasts structured telemetry events to connected WebSocket clients."""

    def __init__(self, max_recent: int = 200) -> None:
        self._connections: set[WebSocket] = set()
        self.recent_events: deque[TelemetryEvent] = deque(maxlen=max_recent)

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def broadcast(self, event: TelemetryEvent) -> None:
        self.recent_events.append(event)
        if not self._connections:
            return
        payload = event.model_dump(mode="json")
        dead: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.discard(ws)

    async def emit(
        self,
        event_type: TelemetryEventType,
        payload: dict[str, Any] | None = None,
        *,
        provider_id: str | None = None,
        job_id: str | None = None,
    ) -> TelemetryEvent:
        event = TelemetryEvent(
            event_type=event_type,
            timestamp=utc_now_iso(),
            provider_id=provider_id,
            job_id=job_id,
            payload=payload or {},
        )
        await self.broadcast(event)
        return event

    @property
    def connection_count(self) -> int:
        return len(self._connections)
