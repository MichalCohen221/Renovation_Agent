"""Project-scoped read-only toolbelt.

Gives an agent a small, safe set of *actions* over a single project directory so it can
ground its explanations in the real code (read a file, jump to a line, search, find
references) instead of hallucinating. Every path is confined to `root` — nothing outside
the project can be read. Read-only by design: no writes, no execution, no network.

Generic: point `root` at any project. The onboarding-mentor agent resolves `root` from
its agent.yaml `project_root`, so swapping projects is a one-line config change.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# Directories that never contain teachable source — skipped in searches.
_SKIP_DIRS = {
    "bin", "obj", ".git", ".vs", ".idea", "node_modules", "packages",
    "TestResults", "TestResult", "__pycache__", ".data", "currentReporter",
}
# Only these extensions are searched/opened by default (text/code).
_TEXT_EXT = {
    ".cs", ".md", ".txt", ".json", ".xml", ".yaml", ".yml", ".config",
    ".properties", ".sql", ".csproj", ".sln", ".razor", ".cshtml", ".ts", ".js",
}
_MAX_READ_LINES = 250          # cap a single read_file window
_MAX_FILE_BYTES = 2_000_000    # skip files larger than this when searching


@dataclass
class ProjectReader:
    root: Path

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    # --- path safety ------------------------------------------------------
    def _resolve(self, rel: str) -> Path:
        """Resolve a project-relative path, refusing anything outside root."""
        rel = (rel or "").strip().replace("\\", "/").lstrip("/")
        target = (self.root / rel).resolve()
        try:
            target.relative_to(self.root)
        except ValueError:
            raise PermissionError(f"path '{rel}' is outside the project root")
        return target

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    # --- actions ----------------------------------------------------------
    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        """Return a numbered window of a file so the model can cite exact lines."""
        target = self._resolve(path)
        if not target.is_file():
            return f"[error] file not found: {path}"
        try:
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception as exc:
            return f"[error] cannot read {path}: {exc}"

        total = len(lines)
        start = max(1, start_line)
        end = total if end_line is None else min(end_line, total)
        if end - start + 1 > _MAX_READ_LINES:
            end = start + _MAX_READ_LINES - 1
        window = lines[start - 1:end]
        body = "\n".join(f"{i:>5}| {ln}" for i, ln in enumerate(window, start=start))
        header = f"[{self._rel(target)}  lines {start}-{end} of {total}]"
        return f"{header}\n{body}" if body else f"{header}\n(empty)"

    def list_dir(self, path: str = ".") -> str:
        """List a directory (folders first, '/'-suffixed), skipping build/output dirs."""
        target = self._resolve(path)
        if not target.is_dir():
            return f"[error] not a directory: {path}"
        dirs, files = [], []
        for entry in sorted(target.iterdir(), key=lambda p: p.name.lower()):
            if entry.name in _SKIP_DIRS:
                continue
            (dirs if entry.is_dir() else files).append(
                entry.name + ("/" if entry.is_dir() else ""))
        listing = "\n".join(dirs + files) or "(empty)"
        return f"[{self._rel(target) or '.'}]\n{listing}"

    def search_text(self, query: str, glob: str = "", max_results: int = 30) -> str:
        """Case-insensitive substring search across text/code files under the project."""
        if not query.strip():
            return "[error] empty query"
        needle = query.lower()
        ext_filter = self._glob_to_ext(glob)
        hits: list[str] = []
        for file in self._iter_text_files(ext_filter):
            try:
                if file.stat().st_size > _MAX_FILE_BYTES:
                    continue
                for n, line in enumerate(
                        file.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if needle in line.lower():
                        hits.append(f"{self._rel(file)}:{n}: {line.strip()[:160]}")
                        if len(hits) >= max_results:
                            return self._fmt_hits(query, hits, capped=True)
            except Exception:
                continue
        return self._fmt_hits(query, hits, capped=False)

    def find_references(self, symbol: str, max_results: int = 40) -> str:
        """Find where a symbol (class/method/property name) appears across the project.

        Lexical, not semantic — good enough to point a learner at the definition and the
        call sites. Semantic precision (Roslyn) is a future upgrade behind this same call.
        """
        return self.search_text(symbol, glob="*.cs", max_results=max_results)

    # --- helpers ----------------------------------------------------------
    def _iter_text_files(self, ext_filter: set[str]):
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in filenames:
                ext = os.path.splitext(name)[1].lower()
                if ext in (ext_filter or _TEXT_EXT):
                    yield Path(dirpath) / name

    @staticmethod
    def _glob_to_ext(glob: str) -> set[str]:
        """Turn a light glob like '*.cs' / '**/*.md' into an extension filter."""
        glob = (glob or "").strip()
        if not glob:
            return set()
        ext = os.path.splitext(glob)[1].lower()
        return {ext} if ext else set()

    @staticmethod
    def _fmt_hits(query: str, hits: list[str], *, capped: bool) -> str:
        if not hits:
            return f"אין תוצאות עבור '{query}'."
        head = f"תוצאות עבור '{query}' ({len(hits)}{'+' if capped else ''}):"
        return head + "\n" + "\n".join(hits)


# --- OpenAI tool schemas (exposed to the model) ---------------------------
TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "קורא חלון שורות מקובץ בפרויקט (עם מספרי שורות). השתמש כדי לעגן "
                           "כל הסבר בקוד האמיתי ולצטט שורה מדויקת. נתיב יחסי לשורש הפרויקט.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "נתיב יחסי לשורש הפרויקט"},
                    "start_line": {"type": "integer", "default": 1},
                    "end_line": {"type": "integer", "description": "שורת סיום (אופציונלי)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "מציג את תוכן תיקייה בפרויקט (תיקיות תחילה). שימושי לנווט ולהראות מבנה.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "default": "."}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_text",
            "description": "חיפוש טקסט (לא רגיש לאותיות) על פני קבצי הקוד/טקסט בפרויקט. "
                           "מחזיר file:line לכל התאמה. שימושי לשאלות צד ולמציאת דוגמאות.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "glob": {"type": "string", "description": "סינון סיומת, למשל '*.cs'"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_references",
            "description": "מוצא היכן סמל (מחלקה/מתודה/מאפיין) מופיע בקוד — הגדרה ומקומות שימוש.",
            "parameters": {
                "type": "object",
                "properties": {"symbol": {"type": "string"}},
                "required": ["symbol"],
            },
        },
    },
]

# Tool names this module handles — used by the agent loop to route tool calls.
TOOL_NAMES = {"read_file", "list_dir", "search_text", "find_references"}


def execute(reader: ProjectReader, name: str, args: dict) -> tuple[str, bool]:
    """Dispatch one tool call against a reader. Returns (result_text, ok).

    Errors are returned (not raised) so the model can see and recover from them.
    """
    try:
        if name == "read_file":
            out = reader.read_file(args.get("path", ""),
                                   int(args.get("start_line", 1) or 1),
                                   args.get("end_line"))
        elif name == "list_dir":
            out = reader.list_dir(args.get("path", "."))
        elif name == "search_text":
            out = reader.search_text(args.get("query", ""), args.get("glob", ""))
        elif name == "find_references":
            out = reader.find_references(args.get("symbol", ""))
        else:
            return f"[error] unknown tool '{name}'", False
        return out, not out.startswith("[error]")
    except Exception as exc:
        return f"[error] {exc}", False
