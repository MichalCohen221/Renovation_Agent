"""Saved conversations, kept on this computer until the user deletes them.

One JSON file per conversation, in a folder per user:

    ~/.ai-agents-desktop/conversations/<user>/<conversation id>.json
    ~/.ai-agents-desktop/conversations/<user>/workspace.json     (shopping list, usage)

The content is whatever the screen shows; this module does not interpret it. Files are
replaced atomically, so a crash in the middle of a save leaves the previous version.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import threading
from pathlib import Path
from typing import Any

from core.auth.local_store import home_dir

_ID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")      # a UUID
_LOCK = threading.Lock()


class ConversationStore:
    def __init__(self, email: str):
        # a hash: an email can hold characters that are not allowed in a folder name
        user = hashlib.sha256(email.lower().encode()).hexdigest()[:16]
        self._dir = home_dir() / "conversations" / user

    def _path(self, conversation_id: str) -> Path:
        if not _ID_RE.fullmatch(conversation_id):
            raise KeyError(conversation_id)
        return self._dir / f"{conversation_id}.json"

    @staticmethod
    def _read(path: Path) -> dict[str, Any] | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _write(self, path: Path, data: dict[str, Any]) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def list(self) -> list[dict[str, Any]]:
        """Newest first: {id, title, created, updated, count}."""
        out = []
        for path in self._dir.glob("*.json"):
            if not _ID_RE.fullmatch(path.stem) or (data := self._read(path)) is None:
                continue
            out.append({"id": path.stem, "title": data.get("title", ""),
                        "created": data.get("created", ""), "updated": data.get("updated", ""),
                        "count": len(data.get("turns", []))})
        return sorted(out, key=lambda c: c["updated"], reverse=True)

    def get(self, conversation_id: str) -> dict[str, Any]:
        data = self._read(self._path(conversation_id))
        if data is None:
            raise KeyError(conversation_id)
        return data

    def save(self, conversation_id: str, title: str, turns: list[dict]) -> None:
        path = self._path(conversation_id)
        now = dt.datetime.now(dt.UTC).isoformat()
        with _LOCK:
            created = (self._read(path) or {}).get("created", now)
            self._write(path, {"id": conversation_id, "title": title, "created": created,
                               "updated": now, "turns": turns})

    def delete(self, conversation_id: str) -> None:
        path = self._path(conversation_id)
        if not path.exists():
            raise KeyError(conversation_id)
        path.unlink()

    def workspace(self) -> dict[str, Any]:
        return self._read(self._dir / "workspace.json") or {}

    def save_workspace(self, data: dict[str, Any]) -> None:
        with _LOCK:
            self._write(self._dir / "workspace.json", data)
