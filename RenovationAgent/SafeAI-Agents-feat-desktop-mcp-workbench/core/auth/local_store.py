"""Local user store — used when MongoDB is not configured.

The desktop app is usable on a single computer without a MongoDB Atlas account: when
MONGODB_URI is missing (or is still the template from .env.example), users are kept in
~/.ai-agents-desktop/users.json. Passwords are bcrypt-hashed by service.py exactly as with
MongoDB. Only the few collection methods that service.py uses are implemented.

AI_AGENTS_HOME overrides the folder (used by the tests).
"""

from __future__ import annotations

import json
import os
import secrets
import threading
from pathlib import Path

from pymongo.errors import DuplicateKeyError

_LOCK = threading.Lock()


def home_dir() -> Path:
    raw = os.environ.get("AI_AGENTS_HOME")
    path = Path(raw) if raw else Path.home() / ".ai-agents-desktop"
    path.mkdir(parents=True, exist_ok=True)
    return path


def local_jwt_secret() -> str:
    """A random signing secret, created once per computer (when JWT_SECRET isn't set)."""
    path = home_dir() / "jwt_secret"
    with _LOCK:
        if not path.exists():
            path.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        return path.read_text(encoding="utf-8").strip()


class LocalUsers:
    """The subset of a pymongo Collection that core/auth/service.py needs."""

    def __init__(self, path: Path | None = None):
        self._path = path or home_dir() / "users.json"

    def _load(self) -> dict[str, dict]:
        if not self._path.exists():
            return {}
        return json.loads(self._path.read_text(encoding="utf-8"))

    def _save(self, users: dict[str, dict]) -> None:
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(users, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(self._path)        # atomic: a crash never leaves a half-written file

    def insert_one(self, doc: dict) -> None:
        with _LOCK:
            users = self._load()
            if doc["email"] in users:
                raise DuplicateKeyError("email already exists")
            users[doc["email"]] = doc
            self._save(users)

    def find_one(self, query: dict) -> dict | None:
        with _LOCK:
            return self._load().get(query["email"])

    def update_one(self, query: dict, update: dict) -> None:
        with _LOCK:
            users = self._load()
            user = users.get(query["email"])
            if user is None:
                return
            for field, value in update.get("$push", {}).items():
                user.setdefault(field, []).append(value)
            self._save(users)
