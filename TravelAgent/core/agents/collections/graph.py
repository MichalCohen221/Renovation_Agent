"""The collections agent workflow — quote intake stage.

Graph: START -> guard_input -> (blocked? END : quote_intake_loop) -> END

Same agent shape as the rest of the repo (own graph.py + agent.yaml + nodes.py). Right now
this agent covers only the first slice of the collections flow described in the product
plan: the architect uploads/pastes a quote she already wrote, the agent extracts its stages
and total fee, then negotiates payment terms with her in conversation. Turning a confirmed
case into a live, tracked project (stages, due dates, reminder ladder) is a later addition —
out of scope for this graph.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

import yaml
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from core.agents.collections import nodes
from core.runtime.events import Tracer
from core.runtime.orchestrator import traced
from core.runtime.state import AgentState
from core.tools.skills import load_skills

_DIR = Path(__file__).parent
_CFG = yaml.safe_load((_DIR / "agent.yaml").read_text(encoding="utf-8"))
_SKILLS_TEXT = load_skills(_DIR, _CFG.get("skills", []))


def _route_after_input(state: AgentState) -> str:
    return "END" if state.get("blocked") else "quote_intake_loop"


class CollectionsAgent:
    name = _CFG["name"]
    config = _CFG

    def __init__(self, mock: bool | None = None):
        self.mock = mock

    def build(self, tracer: Tracer):
        loop_node = partial(
            nodes.quote_intake_loop,
            model=_CFG["model"],
            max_output_tokens=_CFG["max_output_tokens"],
            budget_tokens=_CFG["budget_tokens"],
            mock=self.mock,
            skills_text=_SKILLS_TEXT,
        )

        g = StateGraph(AgentState)
        g.add_node("guard_input", traced("guard_input", nodes.guard_input, tracer))
        g.add_node("quote_intake_loop", traced("quote_intake_loop", loop_node, tracer))

        g.add_edge(START, "guard_input")
        g.add_conditional_edges("guard_input", _route_after_input,
                                {"quote_intake_loop": "quote_intake_loop", "END": END})
        g.add_edge("quote_intake_loop", END)

        return g.compile(checkpointer=MemorySaver())


def make_agent(mock: bool | None = None) -> CollectionsAgent:
    return CollectionsAgent(mock=mock)
