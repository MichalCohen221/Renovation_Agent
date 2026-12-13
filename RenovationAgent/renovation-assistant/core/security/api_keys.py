"""Where the OpenRouter key comes from: the environment or the .env file."""

from __future__ import annotations

import os


def resolve_openrouter_key() -> str | None:
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    return key or None
