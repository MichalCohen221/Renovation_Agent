"""HTTP endpoints for the renovation assistant screen (client/src/screens/Renovation.tsx).

The conversation itself runs through the generic WS /ws/run like every other agent. This
router only adds what that screen needs around it: the product list from agent.yaml, the
cost report, a conversation summary, and the knowledge-base refresh with its approval gate.
"""

from __future__ import annotations

import re
import uuid
from collections import OrderedDict
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException
from langgraph.types import Command
from pydantic import BaseModel, Field

from core.agents.renovation import costs, knowledge, learning
from core.agents.renovation import graph as reno_graph
from core.agents.renovation.nodes import EXCLUDED_NOTICE
from core.guardrails.safeai_proxy import SafeAIProxy
from core.memory.conversations import ConversationStore
from core.providers.openrouter import OpenRouterProvider
from core.security.api_keys import resolve_openrouter_key

_SUMMARY_PROMPT = (
    "סכם בעברית, ב-5 נקודות לכל היותר ומשפט קצר אחד בכל נקודה, את השיחה עם עוזר השיפוץ: מה נשאל, אילו מוצרים "
    "ומחירים נמצאו, ומה הצעדים הבאים. אל תוסיף מידע שלא מופיע בשיחה."
)

# refresh runs that wait for the user's yes/no: run_id -> (owner, graph, config)
_PENDING: OrderedDict[str, tuple[str, Any, dict]] = OrderedDict()
_MAX_PENDING = 10


class NodeUsage(BaseModel):
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None


class CostRequest(BaseModel):
    usage_by_node: dict[str, NodeUsage] = {}


class Turn(BaseModel):
    question: str
    answer: str


class SummaryRequest(BaseModel):
    turns: list[Turn] = Field(default_factory=list, max_length=200)


class DraftRequest(BaseModel):
    force: bool = False


class ConversationBody(BaseModel):
    title: str = Field(max_length=200)
    turns: list[dict[str, Any]]


class DecideRequest(BaseModel):
    run_id: str
    approve: bool


def _knowledge_docs() -> list[dict]:
    stale = {d["path"] for d in knowledge.stale_docs()}
    ages = {d["path"]: d["age_days"] for d in knowledge.stale_docs(force=True)}
    docs = []
    for path in sorted(knowledge.CORPUS_DIR.glob("*.md")):
        meta, _ = knowledge.parse_doc(path.read_text(encoding="utf-8"))
        docs.append({
            "title": meta.get("title", path.stem),
            "volatile": meta.get("volatility") == "volatile",
            "updated": str(meta.get("updated", "")),
            "age_days": ages.get(str(path)),
            "stale": str(path) in stale,
        })
    return docs


def build_router(current_user: Callable[..., str]) -> APIRouter:
    """`current_user` is the app's auth dependency (injected to avoid a circular import)."""
    router = APIRouter(prefix="/renovation", tags=["renovation"])

    @router.get("/info")
    def info(email: str = Depends(current_user)) -> dict[str, Any]:
        cfg = reno_graph.RenovationAgent.config
        return {
            "display_name": cfg["display_name"],
            "categories": reno_graph.CATEGORIES,
            "examples": cfg.get("examples", []),
            "excluded_notice": EXCLUDED_NOTICE,
            "model": cfg["model"],
            "demo": resolve_openrouter_key() is None,
            "refresh_days": knowledge.REFRESH_DAYS,
        }

    @router.post("/cost")
    def cost(req: CostRequest, email: str = Depends(current_user)) -> dict[str, Any]:
        return costs.cost_report({n: u.model_dump() for n, u in req.usage_by_node.items()})

    @router.post("/summary")
    def summary(req: SummaryRequest, email: str = Depends(current_user)) -> dict[str, Any]:
        """Short model-written summary. Empty text = no key / model failure (the client
        still exports the full conversation)."""
        provider = OpenRouterProvider(model=reno_graph.RenovationAgent.config["model"],
                                      max_output_tokens=700)
        if provider.mock or not req.turns:
            return {"summary": ""}
        # SafeAIProxy rejects inputs over policies.MAX_INPUT_CHARS: keep the latest part
        convo = "\n".join(f"שאלה: {t.question}\nתשובה: {t.answer}" for t in req.turns)
        convo = re.sub(r"https?://\S+", "", convo)[-3900:]      # long links say nothing here
        try:
            res = SafeAIProxy(provider).complete([
                {"role": "system", "content": _SUMMARY_PROMPT},
                {"role": "user", "content": convo}])
        except Exception:
            return {"summary": ""}
        return {"summary": "" if res.blocked else res.text}

    missing = HTTPException(status_code=404, detail="השיחה הזו לא נמצאה.")

    @router.get("/conversations")
    def conversations(email: str = Depends(current_user)) -> dict[str, Any]:
        return {"conversations": ConversationStore(email).list()}

    @router.get("/conversations/{conversation_id}")
    def conversation(conversation_id: str, email: str = Depends(current_user)) -> dict[str, Any]:
        try:
            return ConversationStore(email).get(conversation_id)
        except KeyError:
            raise missing from None

    @router.put("/conversations/{conversation_id}")
    def conversation_save(conversation_id: str, body: ConversationBody,
                          email: str = Depends(current_user)) -> dict[str, str]:
        try:
            ConversationStore(email).save(conversation_id, body.title, body.turns)
        except KeyError:
            raise missing from None
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"השיחה לא נשמרה במחשב: {exc}") from exc
        return {"status": "ok"}

    @router.delete("/conversations/{conversation_id}")
    def conversation_delete(conversation_id: str,
                            email: str = Depends(current_user)) -> dict[str, str]:
        try:
            ConversationStore(email).delete(conversation_id)
        except KeyError:
            raise missing from None
        return {"status": "ok"}

    @router.get("/workspace")
    def workspace(email: str = Depends(current_user)) -> dict[str, Any]:
        """The shopping list and the accumulated usage, as the screen last saved them."""
        return ConversationStore(email).workspace()

    @router.put("/workspace")
    def workspace_save(body: dict[str, Any], email: str = Depends(current_user)) -> dict[str, str]:
        ConversationStore(email).save_workspace(body)
        return {"status": "ok"}

    @router.get("/knowledge")
    def knowledge_status(email: str = Depends(current_user)) -> dict[str, Any]:
        return {"docs": _knowledge_docs(), "learned": learning.learned_docs()}

    @router.delete("/knowledge/learned/{doc_id}")
    def knowledge_forget(doc_id: str, email: str = Depends(current_user)) -> dict[str, str]:
        if not learning.forget(doc_id):
            raise HTTPException(status_code=404, detail="הנושא הזה כבר לא נמצא במאגר.")
        reno_graph.reload_index()
        return {"status": "ok"}

    @router.post("/knowledge/draft")
    def knowledge_draft(req: DraftRequest, email: str = Depends(current_user)) -> dict[str, Any]:
        """Run the refresh graph up to its human-approval interrupt. Nothing is written."""
        graph = knowledge.build_refresh_graph()
        run_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": run_id}}
        result = graph.invoke({"force": req.force}, config=config)
        waiting = bool(result.get("__interrupt__"))
        if waiting:
            _PENDING[run_id] = (email, graph, config)
            while len(_PENDING) > _MAX_PENDING:
                _PENDING.popitem(last=False)
        drafts = [{"title": d["title"], "sources": d["sources"],
                   "content": knowledge.parse_doc(d["content"])[1].strip()}
                  for d in result.get("drafts", [])]
        return {"run_id": run_id if waiting else None, "drafts": drafts,
                "skipped": result.get("skipped", [])}

    @router.post("/knowledge/decide")
    def knowledge_decide(req: DecideRequest,
                         email: str = Depends(current_user)) -> dict[str, Any]:
        pending = _PENDING.get(req.run_id)
        if pending is None or pending[0] != email:
            raise HTTPException(status_code=404, detail="העדכון כבר לא ממתין לאישור. אפשר להתחיל מחדש.")
        _, graph, config = _PENDING.pop(req.run_id)
        result = graph.invoke(Command(resume=req.approve), config=config)
        written = result.get("written", [])
        if written:
            reno_graph.reload_index()
        return {"written": written}

    return router
