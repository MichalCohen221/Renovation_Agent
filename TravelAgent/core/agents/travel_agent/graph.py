"""The travel_agent workflow.

START -> guard_input -> scope_check -> route_request
  route_request --guide-->  build_guide -> guard_output -> END
  route_request --search--> parse_request --missing?--> ask_clarify -> END
                            parse_request -> load_profile -> retrieve_benefits (RAG)
                            -> approve_search (HITL interrupt [Y/N])
                            -> search_deals (Web) -> build_options
                            -> evaluate_options --fail & retries left--> build_options
                                                --fail & no retries--> drop_invalid_benefits
                                                --pass--> present_options -> END

The checkpointer is module-level so a run that stops at the HITL gate can be resumed
(orchestrator.run_agent(..., resume=..., thread_id=...)) even if the graph is rebuilt.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

import yaml
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from core.agents.travel_agent import nodes
from core.runtime.events import Tracer
from core.runtime.orchestrator import traced
from core.runtime.state import AgentState
from core.security.permissions import PermissionBroker
from core.tools.rag import LexicalIndex, load_corpus
from core.tools.skills import load_skills

_DIR = Path(__file__).parent
_CFG = yaml.safe_load((_DIR / "agent.yaml").read_text(encoding="utf-8"))
_SKILLS_TEXT = load_skills(_DIR, _CFG.get("skills", []))
_INDEX = LexicalIndex(load_corpus(_DIR / "corpus"))

_WEB = _CFG.get("web", {}) or {}
_EVAL = _CFG.get("evaluator", {}) or {}
_BROKER = PermissionBroker(domain_allowlist=_WEB.get("domain_allowlist", []),
                           allow_network=True)
_CHECKPOINTER = MemorySaver()


def _after_blockable(next_node: str):
    def route(state: AgentState) -> str:
        return "END" if state.get("blocked") else next_node
    return route


def _after_route(state: AgentState) -> str:
    return "build_guide" if state.get("intent") == "guide" else "parse_request"


def _after_parse(state: AgentState) -> str:
    if state.get("blocked"):
        return "END"
    return "ask_clarify" if state.get("missing_fields") else "load_profile"


def _after_approval(state: AgentState) -> str:
    return "search_deals" if state.get("search_approved") else "present_options"


def _after_eval(state: AgentState) -> str:
    if state.get("eval_passed"):
        return "present_options"
    if int(state.get("eval_attempts", 0)) <= int(_EVAL.get("max_retries", 1)):
        return "build_options"
    return "drop_invalid_benefits"


class TravelAgent:
    name = _CFG["name"]
    config = _CFG

    def __init__(self, mock: bool | None = None):
        self.mock = mock

    def build(self, tracer: Tracer):
        model, judge = _CFG["model"], _CFG.get("judge_model", _CFG["model"])
        mot, budget = _CFG["max_output_tokens"], _CFG["budget_tokens"]
        common = dict(model=model, max_output_tokens=mot, budget_tokens=budget, mock=self.mock)

        node_fns = {
            "guard_input": nodes.guard_input,
            "scope_check": partial(nodes.scope_check, model=judge, budget_tokens=budget,
                                   mock=self.mock,
                                   enabled=_CFG.get("guardrails", {}).get("scope_check", True)),
            "route_request": nodes.route_request,
            "parse_request": partial(nodes.parse_request, **common),
            "ask_clarify": nodes.ask_clarify,
            "load_profile": nodes.load_profile_node,
            "retrieve_benefits": partial(nodes.retrieve_benefits, index=_INDEX,
                                         top_k=_CFG.get("rag", {}).get("top_k", 5)),
            "approve_search": partial(nodes.approve_search,
                                      max_queries=_WEB.get("max_queries", 4)),
            "search_deals": partial(nodes.search_deals, broker=_BROKER,
                                    max_results=_WEB.get("max_results", 5),
                                    recency=_WEB.get("recency") or None, mock=self.mock),
            "build_options": partial(nodes.build_options, **common, skills_text=_SKILLS_TEXT,
                                     max_options=_EVAL.get("max_options", 4)),
            "evaluate_options": partial(nodes.evaluate_options, model=judge,
                                        budget_tokens=budget, mock=self.mock),
            "drop_invalid_benefits": nodes.drop_invalid_benefits,
            "present_options": nodes.present_options,
            "build_guide": partial(nodes.build_guide, **common, skills_text=_SKILLS_TEXT),
            "guard_output": nodes.guard_output,
        }

        g = StateGraph(AgentState)
        for name, fn in node_fns.items():
            g.add_node(name, traced(name, fn, tracer))

        g.add_edge(START, "guard_input")
        g.add_conditional_edges("guard_input", _after_blockable("scope_check"),
                                {"scope_check": "scope_check", "END": END})
        g.add_conditional_edges("scope_check", _after_blockable("route_request"),
                                {"route_request": "route_request", "END": END})
        g.add_conditional_edges("route_request", _after_route,
                                {"build_guide": "build_guide", "parse_request": "parse_request"})
        # guide branch
        g.add_conditional_edges("build_guide", _after_blockable("guard_output"),
                                {"guard_output": "guard_output", "END": END})
        g.add_edge("guard_output", END)
        # search branch
        g.add_conditional_edges("parse_request", _after_parse,
                                {"ask_clarify": "ask_clarify", "load_profile": "load_profile",
                                 "END": END})
        g.add_edge("ask_clarify", END)
        g.add_edge("load_profile", "retrieve_benefits")
        g.add_edge("retrieve_benefits", "approve_search")
        g.add_conditional_edges("approve_search", _after_approval,
                                {"search_deals": "search_deals",
                                 "present_options": "present_options"})
        g.add_edge("search_deals", "build_options")
        g.add_conditional_edges("build_options", _after_blockable("evaluate_options"),
                                {"evaluate_options": "evaluate_options", "END": END})
        g.add_conditional_edges("evaluate_options", _after_eval,
                                {"present_options": "present_options",
                                 "build_options": "build_options",
                                 "drop_invalid_benefits": "drop_invalid_benefits"})
        g.add_edge("drop_invalid_benefits", "present_options")
        g.add_edge("present_options", END)

        return g.compile(checkpointer=_CHECKPOINTER)


def make_agent(mock: bool | None = None) -> TravelAgent:
    return TravelAgent(mock=mock)
