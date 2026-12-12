"""Node functions for the onboarding-mentor agent.

Flow: guard_input -> (blocked? END : mentor_loop) -> END

`mentor_loop` is a bounded tool-calling loop (same shape as the workbench agent) but the
toolbelt is the read-only, project-scoped `project_reader` (read_file / list_dir /
search_text / find_references). The system prompt carries three things:
  * the mentor persona + pedagogy (SKILL.md),
  * the curriculum (the "route" to teach), and
  * the learner's saved progress (so it can resume across sessions).

After the model answers, we parse the trailing `@@PROGRESS@@ {json}` marker, persist the
LearningState, and strip the marker from what the learner sees.
"""

from __future__ import annotations

import json

import yaml

from core.agents.onboarding_mentor.learning_state import (
    LearningState,
    load_progress,
    save_progress,
)
from core.guardrails import policies
from core.memory.short_term import build_messages
from core.providers.openrouter import BudgetExceeded, OpenRouterProvider
from core.runtime.events import Tracer
from core.runtime.state import AgentState
from core.tools import project_reader

SYSTEM_PROMPT = (
    "אתה חונך (Onboarding Mentor) שמלווה מפתח/ת חדש/ה בפרויקט, צעד אחר צעד. "
    "ענה בעברית תקנית וברורה. עקוב אחרי תוכנית החניכה (ה-curriculum) שמצורפת, "
    "לַמֵּד נושא אחד בכל פעם, ובסס כל הסבר על הקוד האמיתי בעזרת הכלים — אל תמציא. "
    "בקש מהמשתמש לפעול, המתן לתגובתו, ובדוק הבנה לפני שממשיכים."
)

_PROGRESS_TAG = "@@PROGRESS@@"
_PREVIEW = 800   # chars of a tool result kept for the UI log


def _system_prompt(skills_text: str, curriculum: dict, progress: LearningState) -> str:
    parts = [SYSTEM_PROMPT]
    if skills_text:
        parts.append(skills_text)
    parts.append("## תוכנית החניכה (עקוב אחריה לפי הסדר)\n"
                 + yaml.safe_dump(curriculum, allow_unicode=True, sort_keys=False))
    parts.append("## מצב הלימוד הנוכחי\n" + progress.summary()
                 + f"\n(שיעור נוכחי: {progress.current_lesson or '—'}, "
                 f"צעד: {progress.current_step}, הושלמו: {progress.completed or '—'})")
    if progress.current_lesson or progress.completed:
        parts.append("המשתמש חוזר לסיור קיים — פתח בקצרה ב'נמשיך מאיפה שעצרנו' והמשך "
                     "מהצעד הנוכחי. אל תתחיל מההתחלה.")
    else:
        parts.append("זו תחילת הסיור — הצג את עצמך בקצרה והתחל מהשיעור הראשון.")
    return "\n\n".join(parts)


def guard_input(state: AgentState) -> dict:
    res = policies.check_input(state.get("user_input", ""))
    if not res.ok:
        return {"blocked": True, "block_reason": res.reason,
                "final_answer": "לא ניתן לעבד את הבקשה (הקלט לא תקין). נסי לנסח מחדש."}
    return {"blocked": False}


def _strip_progress(text: str) -> tuple[str, dict | None]:
    """Split off the trailing @@PROGRESS@@ {json} marker. Returns (visible_text, data)."""
    idx = text.rfind(_PROGRESS_TAG)
    if idx == -1:
        return text.strip(), None
    visible = text[:idx].rstrip()
    raw = text[idx + len(_PROGRESS_TAG):].strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = None
    return visible, data


def _apply_progress(progress: LearningState, data: dict) -> LearningState:
    for key in ("current_lesson", "current_step", "current_topic",
                "completed", "percent", "awaiting_confirmation"):
        if key in data and data[key] is not None:
            setattr(progress, key, data[key])
    return progress


def mentor_loop(state: AgentState, *, model: str, max_output_tokens: int,
                budget_tokens: int, mock: bool | None, skills_text: str,
                curriculum: dict, project_root: str, reader: project_reader.ProjectReader,
                tracer: Tracer, max_iters: int = 6) -> dict:
    learner_id = state.get("learner_id") or "default"
    progress = load_progress(project_root, learner_id)

    provider = OpenRouterProvider(model=model, max_output_tokens=max_output_tokens,
                                  budget_tokens=budget_tokens, mock=mock)
    tools = project_reader.TOOL_SCHEMAS
    messages = build_messages(_system_prompt(skills_text, curriculum, progress),
                              state["user_input"], state.get("history"))

    used = (state.get("usage", {}).get("input_tokens", 0)
            + state.get("usage", {}).get("output_tokens", 0))
    usage = dict(state.get("usage", {}))
    tool_log: list[dict] = list(state.get("tool_calls", []) or [])
    final_text = ""

    for _ in range(max_iters):
        try:
            turn = provider.complete_with_tools(messages, tools, used_tokens=used)
        except BudgetExceeded as exc:
            return {"blocked": True, "block_reason": str(exc),
                    "final_answer": "הבקשה חרגה מתקציב הטוקנים.", "tool_calls": tool_log}

        used += turn.input_tokens + turn.output_tokens
        usage["input_tokens"] = usage.get("input_tokens", 0) + turn.input_tokens
        usage["output_tokens"] = usage.get("output_tokens", 0) + turn.output_tokens

        if not turn.tool_calls:
            final_text = turn.text
            break

        messages.append(turn.raw_message)
        for call in turn.tool_calls:
            step = f"tool:{call.name}"
            started = tracer.node_start(step)
            result, ok = project_reader.execute(reader, call.name, call.arguments)
            tracer.node_end(step, started, ok=ok, info={"args": list(call.arguments.keys())})
            tool_log.append({"tool": call.name, "arguments": call.arguments,
                             "result": result[:_PREVIEW], "ok": ok})
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
    else:
        final_text = final_text or "הגעתי למספר הצעדים המרבי בלי תשובה סופית."

    visible, progress_data = _strip_progress(final_text or "")
    if progress_data:
        _apply_progress(progress, progress_data)
        save_progress(progress)

    out = policies.check_output(visible or "")
    if not out.ok:
        return {"blocked": True, "block_reason": out.reason,
                "final_answer": "התשובה נחסמה על ידי שכבת ה-guardrails.",
                "tool_calls": tool_log, "usage": usage}

    return {"draft_answer": visible, "final_answer": visible, "tool_calls": tool_log,
            "usage": usage, "learning_state": progress.to_dict()}
