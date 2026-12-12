"""The renovation agent workflow.

    START -> guard_input -> (blocked? END : classify)
    (answer_knowledge loops to web_fallback once if the KB passages don't answer the question)
    classify -> knowledge    -> retrieve_knowledge -> (kb_hit? answer_knowledge : web_fallback)
                                web_fallback -> answer_knowledge -> END
             -> price        -> search_prices -> extract_prices -> evaluate_prices
                                evaluate_prices -> (no offers & retries left? search_prices
                                                    : compose_prices) -> END
             -> excluded     -> excluded_notice -> END     (flooring / wall cladding)
             -> out_of_scope -> refuse -> END

Config, skills, the knowledge index and the network broker are loaded once at import.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

import yaml
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from core.agents.renovation import knowledge, nodes
from core.runtime.events import Tracer
from core.runtime.orchestrator import traced
from core.runtime.state import AgentState
from core.security.permissions import PermissionBroker
from core.tools.skills import load_skills

_DIR = Path(__file__).parent
_CFG = yaml.safe_load((_DIR / "agent.yaml").read_text(encoding="utf-8"))
_SKILLS_TEXT = load_skills(_DIR, _CFG.get("skills", []))

_ROUTING = _CFG.get("routing", {}) or {}
_RAG = _CFG.get("rag", {}) or {}
_WEB = _CFG.get("web", {}) or {}

_INDEX = knowledge.build_index()
_BROKER = PermissionBroker(domain_allowlist=_WEB.get("domain_allowlist", []),
                           allow_network=True)

CATEGORIES: list[dict] = _CFG.get("categories", []) or []


def reload_index() -> None:
    """Rebuild the knowledge index (call after the knowledge base was refreshed)."""
    global _INDEX
    _INDEX = knowledge.build_index()


def _after_input(state: AgentState) -> str:
    return "END" if state.get("blocked") else "classify"


def _after_classify(state: AgentState) -> str:
    return {"price": "search_prices", "knowledge": "retrieve_knowledge",
            "excluded": "excluded_notice"}.get(state.get("route", ""), "refuse")


def _after_retrieve(state: AgentState) -> str:
    return "answer_knowledge" if state.get("kb_hit") else "web_fallback"


def _after_answer(state: AgentState) -> str:
    """Feedback loop: the answer node found the KB passages off-topic -> search the web."""
    return "web_fallback" if not state.get("final_answer") else "END"


def _after_evaluate(state: AgentState) -> str:
    """Gate: no grounded offers and a retry left -> search again with a wider query."""
    if not state.get("offers") and \
            int(state.get("price_attempts", 0)) < int(_WEB.get("max_price_attempts", 2)):
        return "search_prices"
    return "compose_prices"


class RenovationAgent:
    name = _CFG["name"]
    config = _CFG

    def __init__(self, mock: bool | None = None, model: str | None = None):
        self.mock = mock
        # optional override (used by the model-comparison eval): one model for every step
        self.model = model or _CFG["model"]
        self.classifier_model = model or _CFG.get("classifier_model", _CFG["model"])

    def build(self, tracer: Tracer):
        llm = dict(model=self.model, max_output_tokens=_CFG["max_output_tokens"],
                   budget_tokens=_CFG["budget_tokens"], mock=self.mock)
        n = {
            "guard_input": nodes.guard_input,
            "classify": partial(
                nodes.classify, model=self.classifier_model,
                budget_tokens=_CFG["budget_tokens"], mock=self.mock,
                excluded_kws=_ROUTING.get("excluded_keywords", []),
                price_kws=_ROUTING.get("price_keywords", []),
                reno_kws=_ROUTING.get("renovation_keywords", []),
                product_kws=_ROUTING.get("product_keywords", [])),
            "excluded_notice": nodes.excluded_notice,
            "refuse": nodes.refuse,
            "retrieve_knowledge": partial(nodes.retrieve_knowledge, index=_INDEX,
                                          top_k=_RAG.get("top_k", 4),
                                          min_score=_RAG.get("min_score", 2.0)),
            "web_fallback": partial(nodes.web_fallback, broker=_BROKER,
                                    max_results=_WEB.get("max_results", 8),
                                    suffix=_WEB.get("knowledge_query_suffix", ""),
                                    mock=self.mock),
            "answer_knowledge": partial(nodes.answer_knowledge, skills_text=_SKILLS_TEXT, **llm),
            "search_prices": partial(nodes.search_prices, broker=_BROKER,
                                     max_results=_WEB.get("max_results", 8),
                                     suffix=_WEB.get("price_query_suffix", ""),
                                     mock=self.mock),
            "extract_prices": partial(nodes.extract_prices, model=self.model,
                                      budget_tokens=_CFG["budget_tokens"], mock=self.mock),
            "evaluate_prices": nodes.evaluate_prices,
            "compose_prices": partial(nodes.compose_prices, skills_text=_SKILLS_TEXT, **llm),
        }

        g = StateGraph(AgentState)
        for name, fn in n.items():
            g.add_node(name, traced(name, fn, tracer))

        g.add_edge(START, "guard_input")
        g.add_conditional_edges("guard_input", _after_input,
                                {"classify": "classify", "END": END})
        g.add_conditional_edges("classify", _after_classify, {
            "search_prices": "search_prices", "retrieve_knowledge": "retrieve_knowledge",
            "excluded_notice": "excluded_notice", "refuse": "refuse"})
        g.add_edge("excluded_notice", END)
        g.add_edge("refuse", END)

        g.add_conditional_edges("retrieve_knowledge", _after_retrieve, {
            "answer_knowledge": "answer_knowledge", "web_fallback": "web_fallback"})
        g.add_edge("web_fallback", "answer_knowledge")
        g.add_conditional_edges("answer_knowledge", _after_answer, {
            "web_fallback": "web_fallback", "END": END})

        g.add_edge("search_prices", "extract_prices")
        g.add_edge("extract_prices", "evaluate_prices")
        g.add_conditional_edges("evaluate_prices", _after_evaluate, {
            "search_prices": "search_prices", "compose_prices": "compose_prices"})
        g.add_edge("compose_prices", END)

        return g.compile(checkpointer=MemorySaver())


def make_agent(mock: bool | None = None, model: str | None = None) -> RenovationAgent:
    return RenovationAgent(mock=mock, model=model)
