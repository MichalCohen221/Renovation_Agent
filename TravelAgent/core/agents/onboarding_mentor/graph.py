"""The onboarding-mentor agent workflow.

Graph: START -> guard_input -> (blocked? END : mentor_loop) -> END

Same agent shape as the rest of the repo (own graph.py + agent.yaml + nodes.py). It teaches
a new developer through a project step by step: it follows an authored curriculum, grounds
every explanation by reading the real code with the project_reader toolbelt, and persists a
Learning State so the learner can resume across sessions.

GENERIC: `project_root` and the curriculum source are resolved from agent.yaml, so pointing
the mentor at a different project is a config change — no code edits.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path

import yaml
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from core.agents.onboarding_mentor import nodes
from core.agents.onboarding_mentor.curriculum import load_curriculum
from core.runtime.events import Tracer
from core.runtime.orchestrator import traced
from core.runtime.state import AgentState
from core.tools.project_reader import ProjectReader
from core.tools.skills import load_skills

_DIR = Path(__file__).parent
_CFG = yaml.safe_load((_DIR / "agent.yaml").read_text(encoding="utf-8"))
_SKILLS_TEXT = load_skills(_DIR, _CFG.get("skills", []))
_CURRICULUM = load_curriculum(_DIR, _CFG)

# Resolve the project the mentor onboards. Supports absolute paths or paths relative to
# this agent's folder. Point this at any project via agent.yaml `project_root`.
_project_root = _CFG.get("project_root", "").strip()
_PROJECT_ROOT = str((Path(_project_root) if Path(_project_root).is_absolute()
                     else _DIR / _project_root).resolve())
_READER = ProjectReader(_PROJECT_ROOT)


def _route_after_input(state: AgentState) -> str:
    return "END" if state.get("blocked") else "mentor_loop"


class OnboardingMentorAgent:
    name = _CFG["name"]
    config = _CFG
    project_root = _PROJECT_ROOT

    def __init__(self, mock: bool | None = None):
        self.mock = mock

    def build(self, tracer: Tracer):
        loop_node = partial(
            nodes.mentor_loop,
            model=_CFG["model"],
            max_output_tokens=_CFG["max_output_tokens"],
            budget_tokens=_CFG["budget_tokens"],
            mock=self.mock,
            skills_text=_SKILLS_TEXT,
            curriculum=_CURRICULUM,
            project_root=_PROJECT_ROOT,
            reader=_READER,
            tracer=tracer,
            max_iters=_CFG.get("max_tool_iters", 6),
        )

        g = StateGraph(AgentState)
        g.add_node("guard_input", traced("guard_input", nodes.guard_input, tracer))
        g.add_node("mentor_loop", traced("mentor_loop", loop_node, tracer))

        g.add_edge(START, "guard_input")
        g.add_conditional_edges("guard_input", _route_after_input,
                                {"mentor_loop": "mentor_loop", "END": END})
        g.add_edge("mentor_loop", END)

        return g.compile(checkpointer=MemorySaver())


def make_agent(mock: bool | None = None) -> OnboardingMentorAgent:
    return OnboardingMentorAgent(mock=mock)
