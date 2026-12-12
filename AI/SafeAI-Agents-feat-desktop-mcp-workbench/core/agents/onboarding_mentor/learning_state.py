"""Learning State — the durable progress that makes "continue where we stopped" work.

Within a single conversation, LangGraph's MemorySaver keeps the chat window. This module
adds the *cross-session* memory: which lesson/step the learner reached, what they completed,
and the percent done — so they can come back days later and resume.

Storage now: a small JSON file per (project, learner). Production seam: swap `_Store` for
MongoDB (the repo already uses it for auth) without changing the callers.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

_STORE_DIR = Path(__file__).parent / "_progress"


@dataclass
class LearningState:
    project_id: str
    learner_id: str = "default"
    current_lesson: str = ""          # lesson id in progress
    current_step: int = 0             # 0-based index within the lesson
    current_topic: str = ""           # human-readable topic label
    completed: list[str] = field(default_factory=list)   # completed lesson ids
    percent: int = 0                  # overall progress 0-100
    awaiting_confirmation: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "LearningState":
        known = {f: data[f] for f in cls.__dataclass_fields__ if f in data}
        return cls(**known)

    def summary(self) -> str:
        """A one-line status for greeting a returning learner."""
        if not self.current_lesson and not self.completed:
            return "מתחילים מהתחלה."
        done = f"הושלמו: {', '.join(self.completed)}. " if self.completed else ""
        return f"{done}נמצאים בשיעור '{self.current_topic or self.current_lesson}' ({self.percent}%)."


def project_id_for(project_root: str) -> str:
    """Stable, filesystem-safe id for a project path."""
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(project_root).name) or "project"
    digest = hashlib.sha1(str(project_root).encode("utf-8")).hexdigest()[:8]
    return f"{name}-{digest}"


class _Store:
    """JSON-file progress store. Replace with a Mongo-backed store for production."""

    def __init__(self, base_dir: Path = _STORE_DIR):
        self.base_dir = base_dir

    def _path(self, project_id: str, learner_id: str) -> Path:
        safe_learner = re.sub(r"[^A-Za-z0-9_-]+", "-", learner_id) or "default"
        return self.base_dir / f"{project_id}__{safe_learner}.json"

    def load(self, project_id: str, learner_id: str) -> LearningState | None:
        path = self._path(project_id, learner_id)
        if not path.is_file():
            return None
        try:
            return LearningState.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            return None

    def save(self, state: LearningState) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        path = self._path(state.project_id, state.learner_id)
        path.write_text(json.dumps(state.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8")


_STORE = _Store()


def load_progress(project_root: str, learner_id: str = "default") -> LearningState:
    pid = project_id_for(project_root)
    return _STORE.load(pid, learner_id) or LearningState(project_id=pid, learner_id=learner_id)


def save_progress(state: LearningState) -> None:
    _STORE.save(state)
