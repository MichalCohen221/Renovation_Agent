"""Agent registry (standalone version: only the renovation agent)."""

from __future__ import annotations

from core.agents.renovation.graph import make_agent as make_renovation

_REGISTRY = {"renovation": make_renovation}


def list_agents() -> list[str]:
    return sorted(_REGISTRY)


def get_agent(name: str, mock: bool | None = None):
    if name not in _REGISTRY:
        raise KeyError(f"unknown agent '{name}'. available: {', '.join(list_agents())}")
    return _REGISTRY[name](mock=mock)
