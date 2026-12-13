"""Load SKILL.md files (without front matter) into one text for the system prompt."""

from __future__ import annotations

import re
from pathlib import Path

_FM = re.compile(r"^---\s*\n.*?\n---\s*\n", re.DOTALL)


def load_skills(agent_dir: Path, names: list[str]) -> str:
    parts = []
    for name in names or []:
        path = Path(agent_dir) / "skills" / name / "SKILL.md"
        if path.is_file():
            parts.append(_FM.sub("", path.read_text(encoding="utf-8")).strip())
    return "\n\n".join(parts)
