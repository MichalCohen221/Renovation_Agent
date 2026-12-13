"""Simple input/output policies."""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_INPUT_CHARS = 4000
_SECRET = re.compile(r"sk-or-[A-Za-z0-9-]{10,}|sk-ant-[A-Za-z0-9-]{10,}")


@dataclass
class PolicyResult:
    ok: bool
    reason: str = ""


def check_input(text: str) -> PolicyResult:
    if not (text or "").strip():
        return PolicyResult(False, "קלט ריק")
    if len(text) > MAX_INPUT_CHARS:
        return PolicyResult(False, f"הקלט ארוך מ-{MAX_INPUT_CHARS} תווים")
    return PolicyResult(True)


def check_output(text: str) -> PolicyResult:
    if _SECRET.search(text or ""):
        return PolicyResult(False, "התשובה הכילה מפתח גישה")
    return PolicyResult(True)
