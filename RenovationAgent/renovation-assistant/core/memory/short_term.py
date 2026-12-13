"""Short-term memory: system prompt + recent turns + the new user message."""

from __future__ import annotations


def build_messages(system: str, user: str, history: list[dict] | None = None,
                   window: int = 12) -> list[dict]:
    msgs = [{"role": "system", "content": system}]
    for m in (history or [])[-window:]:
        if m.get("role") in {"user", "assistant"} and m.get("content"):
            msgs.append({"role": m["role"], "content": m["content"]})
    msgs.append({"role": "user", "content": user})
    return msgs
