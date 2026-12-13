"""Runs an agent graph once: traced nodes, live events, final state with the trace."""

from __future__ import annotations

import time
import uuid
from typing import Callable

from core.runtime.events import Tracer


def traced(name: str, fn: Callable, tracer: Tracer) -> Callable:
    """Wrap a node so every run emits node_start / node_end events (with timing)."""
    def wrapper(state):
        tracer.emit({"type": "node_start", "node": name, "ts": time.time()})
        t0 = time.perf_counter()
        try:
            out = fn(state)
        except Exception as exc:
            tracer.emit({"type": "node_end", "node": name, "ok": False, "error": str(exc),
                         "ms": int((time.perf_counter() - t0) * 1000)})
            raise
        tracer.emit({"type": "node_end", "node": name, "ok": True, "error": None,
                     "ms": int((time.perf_counter() - t0) * 1000)})
        return out
    wrapper.__name__ = name
    return wrapper


def run_agent(agent, user_input: str, history: list[dict] | None = None,
              on_event: Callable[[dict], None] | None = None) -> dict:
    tracer = Tracer(on_event)
    graph = agent.build(tracer)
    config = {"configurable": {"thread_id": str(uuid.uuid4())}, "recursion_limit": 40}
    state = {"user_input": user_input, "agent_name": getattr(agent, "name", ""),
             "history": list(history or []), "usage": {}, "usage_by_node": {}}
    final = dict(graph.invoke(state, config=config))
    final["trace"] = tracer.events
    return final
