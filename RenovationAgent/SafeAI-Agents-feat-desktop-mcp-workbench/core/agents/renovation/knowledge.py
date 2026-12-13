"""Renovation knowledge base (RAG) + the periodic refresh workflow.

Corpus files live in corpus/*.md with a small front matter block:

    ---
    title: מגמות עיצוב
    volatility: volatile        # static = professional knowledge, volatile = trends/models
    updated: 2026-12-09
    refresh_query: "..."        # volatile only: what to search when refreshing
    ---

Volatile files older than `rag.refresh_days` (default 120 ≈ 4 months) are "stale". The
refresh is its own small LangGraph workflow with a human-in-the-loop gate:

    START -> find_stale -> (none? END : draft_updates) -> human_approval (interrupt)
          -> (approved? write_docs : END)

Run it from the agent CLI at startup, or standalone (e.g. from Windows Task Scheduler):
    python -m core.agents.renovation.knowledge --check
    python -m core.agents.renovation.knowledge            # asks [Y/N] before writing
    python -m core.agents.renovation.knowledge --yes      # unattended
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Callable, TypedDict

import yaml
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from core.guardrails.policies import MAX_INPUT_CHARS
from core.guardrails.safeai_proxy import SafeAIProxy
from core.providers.openrouter import OpenRouterProvider
from core.security.permissions import PermissionBroker
from core.tools.rag import Chunk, LexicalIndex, chunk_text, tokenize
from core.tools.web import SearchResult, web_search
from core.tools.web.openrouter_search import openrouter_search

_DIR = Path(__file__).parent
_CFG = yaml.safe_load((_DIR / "agent.yaml").read_text(encoding="utf-8"))
_RAG = _CFG.get("rag", {}) or {}
_BUNDLED_CORPUS = _DIR / _RAG.get("corpus_dir", "corpus")


def _corpus_dir() -> Path:
    """Source checkout: the corpus next to this file. Packaged agent.exe: the bundled files
    live in a temp folder that is wiped on exit, so the corpus is copied once to a user
    folder (RENOVATION_HOME, default ~/RenovationAgent/corpus) where refreshes persist."""
    if not getattr(sys, "frozen", False):
        return _BUNDLED_CORPUS
    import shutil
    home = Path(os.environ.get("RENOVATION_HOME", Path.home() / "RenovationAgent"))
    target = home / "corpus"
    if not target.exists():
        shutil.copytree(_BUNDLED_CORPUS, target)
    return target


CORPUS_DIR = _corpus_dir()
REFRESH_DAYS = int(_RAG.get("refresh_days", 120))

_FM = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
HE_PREFIXES = "הובלמשכ"


# --------------------------------------------------------------------------------------
# documents
# --------------------------------------------------------------------------------------

def parse_doc(text: str) -> tuple[dict, str]:
    m = _FM.match(text)
    if not m:
        return {}, text
    meta = yaml.safe_load(m.group(1)) or {}
    return meta, text[m.end():]


def render_doc(meta: dict, body: str) -> str:
    fm = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{fm}\n---\n\n{body.strip()}\n"


def _as_date(value) -> dt.date | None:
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        return None


def load_kb_chunks(corpus_dir: Path | None = None) -> list[Chunk]:
    """Like tools.rag.load_corpus, but strips front matter and labels chunks by title.
    Without a folder: the whole base, including what was learned from the web."""
    if corpus_dir is None:
        from core.agents.renovation.learning import learned_chunks
        return load_kb_chunks(CORPUS_DIR) + learned_chunks()
    chunks: list[Chunk] = []
    if not corpus_dir.exists():
        return chunks
    for path in sorted(corpus_dir.glob("*.md")):
        meta, body = parse_doc(path.read_text(encoding="utf-8"))
        label = meta.get("title") or path.stem
        for c in chunk_text(body):
            chunks.append(Chunk(doc=label, text=c, tokens=tokenize(c)))
    return chunks


def build_index(corpus_dir: Path | None = None) -> LexicalIndex:
    return LexicalIndex(load_kb_chunks(corpus_dir))


# question words and fillers: they match every document and make weak hits look strong
STOPWORDS = set("""
איך מה מי איזה איזו אילו כמה למה מתי איפה האם יש אין זה זו זאת את של על עם אל גם או אם
לא כן כל הוא היא הם הן אני אתה אנחנו לי לך לו לה לנו שלי שלך צריך צריכה צריכים אפשר
כדאי מומלץ טוב יותר פחות הכי בין לפני אחרי כמו רק עוד מאוד עושים לעשות
""".split())


def expand_query(query: str) -> str:
    """Prepare a Hebrew query for BM25: drop stopwords, and also search each word without
    its glued prefix ('לחדרים' -> 'חדרים'), which a lexical index can't see on its own."""
    terms = [t for t in tokenize(query) if t not in STOPWORDS]
    extra = [t[1:] for t in terms if len(t) > 3 and t[0] in HE_PREFIXES]
    return " ".join(terms + extra)


def stale_docs(corpus_dir: Path = CORPUS_DIR, days: int = REFRESH_DAYS,
               today: dt.date | None = None, force: bool = False) -> list[dict]:
    today = today or dt.date.today()
    out = []
    for path in sorted(corpus_dir.glob("*.md")):
        meta, _ = parse_doc(path.read_text(encoding="utf-8"))
        if meta.get("volatility") != "volatile":
            continue
        updated = _as_date(meta.get("updated"))
        age = max(0, (today - updated).days) if updated else 10_000
        if force or age >= days:
            out.append({"path": str(path), "title": meta.get("title", path.stem),
                        "age_days": age})
    return out


# --------------------------------------------------------------------------------------
# refresh workflow (LangGraph + HITL interrupt)
# --------------------------------------------------------------------------------------

class RefreshState(TypedDict, total=False):
    force: bool
    docs: list[dict]          # stale docs: {path, title, age_days}
    drafts: list[dict]        # {path, title, content, sources}
    skipped: list[str]        # human-readable reasons
    approved: bool
    written: list[str]


_REWRITE_PROMPT = (
    "אתה עורך מאגר ידע לעוזר שיפוץ ביתי בישראל. עדכן את המסמך לפי תוצאות החיפוש העדכניות. "
    "כתוב בעברית פשוטה, בפורמט Markdown, עם כותרות קצרות. השתמש רק במידע שמופיע במסמך "
    "הקיים או בתוצאות החיפוש, ואל תמציא. בלי מחירים. אל תכתוב front matter."
)


def _find_stale(state: RefreshState) -> dict:
    return {"docs": stale_docs(CORPUS_DIR, REFRESH_DAYS, force=state.get("force", False)),
            "drafts": [], "skipped": []}


def _web_results(query: str, broker: PermissionBroker) -> list[SearchResult]:
    web = _CFG.get("web", {}) or {}
    if web.get("backend") == "openrouter":
        return openrouter_search(query, broker=broker, max_results=8, **web["openrouter"])[0]
    return web_search(query, broker=broker, max_results=8, recency="m", mock=False)


def _draft_updates(state: RefreshState, *, broker: PermissionBroker, mock: bool | None) -> dict:
    drafts, skipped = [], []
    provider = OpenRouterProvider(model=_CFG["model"], max_output_tokens=1200,
                                  budget_tokens=None, mock=mock)
    if provider.mock:
        return {"drafts": [], "skipped": ["אין מפתח OpenRouter (מצב mock), ולכן לא עודכן אף "
                                          "מסמך. מסמך לא נכתב מחדש מתשובת דמה."]}
    proxy = SafeAIProxy(provider)
    for d in state.get("docs", []):
        meta, body = parse_doc(Path(d["path"]).read_text(encoding="utf-8"))
        query = meta.get("refresh_query") or d["title"]
        try:
            results = _web_results(query, broker)
        except Exception as exc:
            skipped.append(f"{d['title']}: החיפוש נכשל ({exc})")
            continue
        if not results:
            skipped.append(f"{d['title']}: החיפוש לא החזיר תוצאות")
            continue
        # the guardrail caps the whole input, so the results share what the document leaves
        share = max(150, (MAX_INPUT_CHARS - len(body) - 200) // len(results))
        ctx = "\n\n".join(f"[{i}] {r.title}\n{r.snippet}"[:share]
                          for i, r in enumerate(results, start=1))
        try:
            res = proxy.complete([
                {"role": "system", "content": _REWRITE_PROMPT},
                {"role": "user", "content": f"המסמך הקיים:\n{body}\n\nתוצאות חיפוש:\n{ctx}"},
            ])
        except Exception as exc:
            skipped.append(f"{d['title']}: שגיאה מול המודל ({exc})")
            continue
        if res.blocked or not res.text.strip():
            skipped.append(f"{d['title']}: התשובה נחסמה או ריקה")
            continue
        meta = dict(meta)
        meta["updated"] = dt.date.today().isoformat()
        meta["sources"] = [r.url for r in results]
        drafts.append({"path": d["path"], "title": d["title"],
                       "content": render_doc(meta, res.text), "sources": meta["sources"]})
    return {"drafts": drafts, "skipped": skipped}


def _human_approval(state: RefreshState) -> dict:
    titles = [d["title"] for d in state.get("drafts", [])]
    answer = interrupt({"question": "לעדכן את המסמכים הבאים במאגר הידע?", "docs": titles})
    return {"approved": bool(answer)}


def _write_docs(state: RefreshState) -> dict:
    written = []
    for d in state.get("drafts", []):
        Path(d["path"]).write_text(d["content"], encoding="utf-8")
        written.append(d["title"])
    return {"written": written}


def build_refresh_graph(mock: bool | None = None):
    web = _CFG.get("web", {}) or {}
    broker = PermissionBroker(domain_allowlist=web.get("domain_allowlist", []),
                              allow_network=True)
    g = StateGraph(RefreshState)
    g.add_node("find_stale", _find_stale)
    g.add_node("draft_updates", lambda s: _draft_updates(s, broker=broker, mock=mock))
    g.add_node("human_approval", _human_approval)
    g.add_node("write_docs", _write_docs)
    g.add_edge(START, "find_stale")
    g.add_conditional_edges("find_stale", lambda s: "draft_updates" if s.get("docs") else END)
    g.add_conditional_edges("draft_updates",
                            lambda s: "human_approval" if s.get("drafts") else END)
    g.add_conditional_edges("human_approval",
                            lambda s: "write_docs" if s.get("approved") else END)
    g.add_edge("write_docs", END)
    return g.compile(checkpointer=MemorySaver())


def run_refresh(approve: Callable[[dict], bool], *, force: bool = False,
                mock: bool | None = None) -> RefreshState:
    """Run the refresh workflow. `approve(payload)` is called at the HITL gate."""
    graph = build_refresh_graph(mock=mock)
    config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    result = graph.invoke({"force": force}, config=config)
    while result.get("__interrupt__"):
        payload = result["__interrupt__"][0].value
        result = graph.invoke(Command(resume=approve(payload)), config=config)
    return result


def ask_yes_no(payload: dict) -> bool:
    print(payload["question"])
    for t in payload.get("docs", []):
        print(f"  - {t}")
    return input("[Y/N] > ").strip().lower() in {"y", "yes", "כ", "כן"}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Refresh the renovation knowledge base.")
    p.add_argument("--check", action="store_true", help="only list stale documents")
    p.add_argument("--force", action="store_true", help="refresh all volatile documents now")
    p.add_argument("--yes", action="store_true", help="approve without asking (scheduled run)")
    p.add_argument("--mock", action="store_true")
    args = p.parse_args(argv)

    if args.check:
        docs = stale_docs(CORPUS_DIR, REFRESH_DAYS, force=args.force)
        if not docs:
            print("מאגר הידע מעודכן. אין מסמכים שדורשים עדכון.")
        for d in docs:
            print(f"- {d['title']} (עודכן לפני {d['age_days']} ימים)")
        return 0

    approve = (lambda _p: True) if args.yes else ask_yes_no
    result = run_refresh(approve, force=args.force, mock=True if args.mock else None)
    if not result.get("docs"):
        print("מאגר הידע מעודכן. אין מסמכים שדורשים עדכון.")
    for s in result.get("skipped", []):
        print(f"דילוג: {s}")
    for t in result.get("written", []):
        print(f"עודכן: {t}")
    if result.get("drafts") and not result.get("approved"):
        print("העדכון בוטל. לא נכתב אף קובץ.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
