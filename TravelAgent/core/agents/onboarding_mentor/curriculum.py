"""Curriculum source — where the onboarding "route" comes from.

The mentor agent runs a curriculum but does not care *how* it was produced. This seam lets
us swap the source without touching the graph, the state, or the toolbelt:

    AuthoredSource   [now]    reads a hand-written curriculum.yaml (the pedagogical spine).
    TfsWikiSource    [future] takes an ordered `route` of topics, pulls the matching TFS
                              wiki pages + related code, and builds the lessons itself — so
                              the user only writes the route, not each step.

A curriculum is a plain dict: {"title", "lessons": [{"id","title","intro","steps":[...]}]}.
Keep it JSON-serializable so it can live in AgentState and render in the UI.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import yaml


class CurriculumSource(Protocol):
    def load(self) -> dict:
        """Return the curriculum dict: {'title': str, 'lessons': [...]}."""
        ...


class AuthoredSource:
    """Loads a hand-written curriculum.yaml sitting next to the agent."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict:
        if not self.path.is_file():
            return {"title": "", "lessons": []}
        data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        data.setdefault("lessons", [])
        # Respect an optional `route`: reorder/filter lessons by id.
        route = data.get("route")
        if route:
            by_id = {les.get("id"): les for les in data["lessons"]}
            data["lessons"] = [by_id[i] for i in route if i in by_id]
        return data


class TfsWikiSource:
    """[stub — future] Build a curriculum from a TFS wiki + code, given only a route.

    Intended shape: the user provides `route = ["db-layer", "api-layer", ...]`; this source
    fetches each topic's wiki page and the code it references, and synthesizes lessons in
    the same dict shape AuthoredSource returns. Wired here only as a seam — not implemented.
    """

    def __init__(self, *, wiki_base_url: str, route: list[str], pat_env: str = "TFS_PAT"):
        self.wiki_base_url = wiki_base_url
        self.route = route
        self.pat_env = pat_env

    def load(self) -> dict:  # pragma: no cover - future work
        raise NotImplementedError(
            "TfsWikiSource is a planned source. For now use AuthoredSource (curriculum.yaml)."
        )


def load_curriculum(agent_dir: Path, cfg: dict) -> dict:
    """Resolve the configured curriculum source and load it.

    agent.yaml controls the source under `curriculum:`:
        curriculum:
          source: authored          # authored | tfs_wiki (future)
          path: curriculum.yaml      # for authored
    """
    conf = (cfg.get("curriculum") or {})
    source = conf.get("source", "authored")
    if source == "authored":
        return AuthoredSource(agent_dir / conf.get("path", "curriculum.yaml")).load()
    if source == "tfs_wiki":
        return TfsWikiSource(
            wiki_base_url=conf.get("wiki_base_url", ""),
            route=conf.get("route", []),
        ).load()
    raise ValueError(f"unknown curriculum source '{source}'")
