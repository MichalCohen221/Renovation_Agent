"""Node functions for the collections agent's quote-intake flow.

Flow: guard_input -> (blocked? END : quote_intake_loop) -> END

`quote_intake_loop` walks the architect through the flow diagrammed for this agent:
  1. analyzing              - she pastes/describes a quote she already wrote; the model
                               extracts client, total fee, hourly overage rate, and the
                               stage list exactly as written (never invents stages).
  2. awaiting_payment_choice - the agent asks how she wants to be paid (upfront + stages /
                               stages only / half-half / custom) and parses her free-text
                               answer into a payment_model + upfront_percent.
  3. awaiting_breakdown      - the agent asks how to split the remainder across stages (or
                               offers a standard percentage split) and parses her answer
                               into per-stage percentages.
  4. awaiting_confirmation   - the node (not the model) computes the ₪ schedule from the
                               percentages and shows it for approval.
  5. confirmed               - she approves; the case is ready to go live (picked up by a
                               later node/agent — out of scope here).

Architecture rule (per the product plan, A-09): money and dates are never computed by the
model. The model only extracts/interprets free text into structured fields (labels,
percentages, choices); `_compute_schedule` — plain Python — turns those into ₪ amounts.
"""

from __future__ import annotations

import json

from core.agents.collections.quote_state import (
    STATUS_ANALYZING,
    STATUS_AWAITING_BREAKDOWN,
    STATUS_AWAITING_CONFIRMATION,
    STATUS_AWAITING_PAYMENT_CHOICE,
    STATUS_CONFIRMED,
    PaymentInstallment,
    QuoteIntake,
    load_case,
    new_case_id,
    save_case,
)
from core.guardrails import policies
from core.guardrails.safeai_proxy import SafeAIProxy
from core.memory.short_term import build_messages
from core.providers.openrouter import BudgetExceeded, OpenRouterProvider
from core.runtime.state import AgentState

SYSTEM_PROMPT = (
    "את/ה עוזר/ת גבייה למשרד אדריכלות קטן בישראל. תפקידך היחיד כרגע: לקלוט הצעת מחיר "
    "שהאדריכלית כבר כתבה וניסחה בעצמה ללקוח, לנתח אותה, ואז לברר איתה איך היא רוצה שהתשלום "
    "ייגבה. אל תמציא/י מספרים או שלבים שלא כתובים בטקסט שהיא נתנה. ענה/י בעברית טבעית, קצרה "
    "וממוקדת — כמו הודעת וואטסאפ, לא מסמך רשמי.\n\n"
    "אסור לך לחשב סכומי כסף בעצמך (אחוז כפול סכום) — זה נעשה בקוד דטרמיניסטי אחרי שאת/ה "
    "מפרש/ת את מה שהיא אמרה. תפקידך הוא הבנה וניסוח בלבד.\n\n"
    "בכל תשובה, סיימי עם שורת מצב נסתרת בפורמט המדויק (המשתמשת לא רואה אותה):\n"
    "@@CASE@@ {\"status\": \"...\", ...}\n"
    "השדות האפשריים בשורת המצב: client_name (מחרוזת), total_fee (מספר), "
    "hourly_rate_overage (מספר), detected_stages (רשימת מחרוזות לפי סדר ההצעה), "
    "existing_terms (מחרוזת אם כתובים תנאי תשלום בהצעה עצמה), payment_model "
    "(אחד מ: upfront_plus_stages, stages_only, half_half, custom), "
    "upfront_percent (מספר 0-100, רק אם יש מקדמה), "
    "stage_percents (רשימת מספרים 0-100, מקבילה ל-detected_stages לפי הסדר, "
    "כך שביחד עם upfront_percent הסכום הוא 100), "
    "status (אחד מ: analyzing, awaiting_payment_choice, awaiting_breakdown, "
    "awaiting_confirmation, confirmed). כללי/כלול רק שדות שהשתנו או שאת/ה בטוח/ה בהם."
)

_CASE_TAG = "@@CASE@@"

_STAGE_INSTRUCTIONS = {
    STATUS_ANALYZING: (
        "זו הצעת המחיר שהאדריכלית שלחה (טקסט חופשי, אולי מועתק ממסמך). חלצי ממנה: שם "
        "הלקוח, הסכום הכולל, תעריף לשעה נוספת (אם מוזכר), ורשימת שלבי העבודה כפי שהם "
        "מופיעים בהצעה עצמה — אל תמציאי שלבים סטנדרטיים אם הם לא כתובים שם. הציגי סיכום "
        "קצר של מה שהבנת (רשימת שלבים + סכום כולל + שעה נוספת אם יש), ואז שאלי: "
        "'איך תרצי שיגבה את הכסף? (א) מקדמה ואז לפי שלבים (ב) הכל לפי שלבים "
        "(ג) חצי בהתחלה חצי בסוף (ד) משהו אחר'. עדכני status ל-awaiting_payment_choice."
    ),
    STATUS_AWAITING_PAYMENT_CHOICE: (
        "היא ענתה על 'איך לגבות'. פרשי את הבחירה שלה ל-payment_model, ואם רלוונטי גם "
        "upfront_percent. אחר כך שאלי איך לחלק את הסכום (או השארית אחרי המקדמה) בין "
        "השלבים, והציעי חלוקה סטנדרטית (למשל 20/30/20/20/10 אם יש 5 שלבים, או חלוקה שווה "
        "אם אין סיבה אחרת) שהיא יכולה לאשר בלחיצה או לשנות. עדכני status ל-"
        "awaiting_breakdown."
    ),
    STATUS_AWAITING_BREAKDOWN: (
        "היא ענתה על חלוקת השלבים. פרשי לרשימת stage_percents (אחוז לכל שלב, לפי הסדר "
        "ב-detected_stages, כך שביחד עם upfront_percent הכל מסתכם ל-100). אל תחשבי סכומי "
        "₪ בעצמך — רק אחוזים; הקוד יחשב את הסכומים ויציג טבלה מיד אחרי התשובה שלך. "
        "עדכני status ל-awaiting_breakdown."
    ),
    STATUS_AWAITING_CONFIRMATION: (
        "לוח התשלומים המחושב כבר הוצג לה. אם היא מאשרת — עדכני status ל-confirmed ואמרי "
        "שהתיק ייפתח עם לוח התשלומים הזה. אם היא מבקשת שינוי — שאלי מה לשנות ועדכני "
        "status בחזרה ל-awaiting_payment_choice או awaiting_breakdown לפי הצורך."
    ),
    STATUS_CONFIRMED: (
        "התיק כבר אושר. אם היא כותבת שוב, אשרי שהתיק פעיל ושלוח התשלומים נשמר; אין צורך "
        "לשנות status."
    ),
}


def guard_input(state: AgentState) -> dict:
    """Input guardrail as an explicit, traceable step."""
    res = policies.check_input(state.get("user_input", ""))
    if not res.ok:
        return {
            "blocked": True,
            "block_reason": res.reason,
            "final_answer": "לא ניתן לעבד את הבקשה (הקלט לא תקין). נסי לנסח מחדש.",
        }
    return {"blocked": False}


def _system_prompt(skills_text: str, case: QuoteIntake) -> str:
    parts = [SYSTEM_PROMPT]
    if skills_text:
        parts.append(skills_text)
    parts.append("## מצב התיק הנוכחי\n" + case.summary())
    instructions = _STAGE_INSTRUCTIONS.get(case.status, _STAGE_INSTRUCTIONS[STATUS_ANALYZING])
    parts.append("## מה לעשות עכשיו\n" + instructions)
    return "\n\n".join(parts)


def _strip_case_marker(text: str) -> tuple[str, dict | None]:
    """Split off the trailing @@CASE@@ {json} marker. Returns (visible_text, data)."""
    idx = text.rfind(_CASE_TAG)
    if idx == -1:
        return text.strip(), None
    visible = text[:idx].rstrip()
    raw = text[idx + len(_CASE_TAG):].strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = None
    return visible, data


def _apply_case_update(case: QuoteIntake, data: dict) -> list[float] | None:
    """Apply the model's extracted fields onto the case in place. Returns stage_percents
    separately since they aren't stored on QuoteIntake directly (they feed _compute_schedule,
    the deterministic step that turns percentages into ₪ amounts)."""
    for key in ("client_name", "total_fee", "hourly_rate_overage", "detected_stages",
               "existing_terms", "payment_model", "upfront_percent", "status"):
        if key in data and data[key] is not None:
            setattr(case, key, data[key])
    return data.get("stage_percents")


def _compute_schedule(case: QuoteIntake, stage_percents: list[float]) -> list[PaymentInstallment]:
    """Deterministic money math — the model never does this. Turns percentages into ₪
    amounts against the total fee the model extracted from the quote."""
    schedule: list[PaymentInstallment] = []
    if case.upfront_percent:
        schedule.append(PaymentInstallment(
            label="מקדמה",
            percent=case.upfront_percent,
            amount=round(case.total_fee * case.upfront_percent / 100, 2),
        ))
    for name, pct in zip(case.detected_stages, stage_percents):
        schedule.append(PaymentInstallment(
            label=name,
            percent=pct,
            amount=round(case.total_fee * pct / 100, 2),
        ))
    return schedule


def _render_schedule_table(case: QuoteIntake) -> str:
    """Plain-text Hebrew table of the computed schedule, rendered by code so the numbers
    the architect sees are always the deterministic ones, never the model's own math."""
    lines = ["לוח התשלומים המחושב:"]
    for row in case.payment_schedule:
        pct = f"{row.percent:.0f}%" if row.percent is not None else "—"
        amt = f"₪{row.amount:,.0f}" if row.amount is not None else "—"
        lines.append(f"  • {row.label}: {pct} = {amt}")
    if case.total_fee:
        lines.append(f"סה״כ: ₪{case.total_fee:,.0f}")
    lines.append("מאשרת? (כן / רוצה לשנות משהו)")
    return "\n".join(lines)


def quote_intake_loop(state: AgentState, *, model: str, max_output_tokens: int,
                      budget_tokens: int, mock: bool | None, skills_text: str = "") -> dict:
    """Call the model through the SafeAI guardrails proxy, interpret its @@CASE@@ marker,
    and — when a breakdown was just parsed — compute and append the payment schedule
    deterministically before returning."""
    case_id = state.get("case_id") or new_case_id()
    case = load_case(case_id)

    provider = OpenRouterProvider(
        model=model, max_output_tokens=max_output_tokens,
        budget_tokens=budget_tokens, mock=mock,
    )
    proxy = SafeAIProxy(provider)

    messages = build_messages(_system_prompt(skills_text, case), state["user_input"],
                              state.get("history"))
    used = state.get("usage", {}).get("input_tokens", 0) + \
        state.get("usage", {}).get("output_tokens", 0)

    try:
        result = proxy.complete(messages, used_tokens=used)
    except BudgetExceeded as exc:
        return {"blocked": True, "block_reason": str(exc),
                "final_answer": "הבקשה חרגה מתקציב הטוקנים שהוגדר לאג'נט.",
                "case_id": case_id}

    usage = dict(state.get("usage", {}))
    if result.completion:
        usage["input_tokens"] = usage.get("input_tokens", 0) + result.completion.input_tokens
        usage["output_tokens"] = usage.get("output_tokens", 0) + result.completion.output_tokens

    if result.blocked:
        return {"blocked": True, "block_reason": result.reason,
                "final_answer": "התשובה נחסמה על ידי שכבת ה-guardrails.",
                "usage": usage, "case_id": case_id}

    visible, case_data = _strip_case_marker(result.text or "")
    stage_percents = _apply_case_update(case, case_data) if case_data else None

    if case.status == STATUS_AWAITING_BREAKDOWN and stage_percents and case.total_fee \
            and case.detected_stages:
        case.payment_schedule = _compute_schedule(case, stage_percents)
        case.status = STATUS_AWAITING_CONFIRMATION
        visible = (visible + "\n\n" + _render_schedule_table(case)).strip()

    save_case(case)

    out = policies.check_output(visible or "")
    if not out.ok:
        return {"blocked": True, "block_reason": out.reason,
                "final_answer": "התשובה נחסמה על ידי שכבת ה-guardrails.",
                "usage": usage, "case_id": case_id}

    return {
        "draft_answer": visible,
        "final_answer": visible,
        "usage": usage,
        "case_id": case_id,
        "case_state": case.to_dict(),
    }
