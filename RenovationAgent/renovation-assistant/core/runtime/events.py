"""Run tracer: collects per-node events and forwards them live to a callback (UI/CLI)."""

from __future__ import annotations

from typing import Callable


class Tracer:
    def __init__(self, on_event: Callable[[dict], None] | None = None):
        self.events: list[dict] = []
        self.on_event = on_event

    def emit(self, event: dict) -> None:
        self.events.append(event)
        if self.on_event:
            try:
                self.on_event(event)
            except Exception:
                pass  # a display problem must never break the agent run
