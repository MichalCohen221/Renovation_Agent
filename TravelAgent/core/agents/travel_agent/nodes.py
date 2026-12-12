"""Node functions for the travel_agent.

Flow (see graph.py):
  guard_input -> scope_check -> route
     route = "guide"   : build_guide -> guard_output
     route = "search"  : parse_request -> (missing info? ask_clarify)
                         -> load_profile -> retrieve_benefits -> approve_search [HITL]
                         -> search_deals -> build_options -> evaluate_options
                         -> (fail & retries left? build_options) -> present_options

Rules this file follows (CLAUDE.md):
  * every model call goes through SafeAIProxy (never straight to the provider),
  * price arithmetic is done in Python, not by the model,
  * the agent never purchases anything: it only produces a booking guide,
  * every LLM node has a deterministic fallback so the graph also runs in --mock mode.
"""

from __future__ import annotations

import json
import re
from typing import Any

from langgraph.types import interrupt

from core.agents.travel_agent.profile import (
    CustomerProfile, load_profile, load_session, save_session,
)
from core.guardrails import policies
from core.guardrails.safeai_proxy import SafeAIProxy
from core.memory.short_term import build_messages
from core.providers.openrouter import BudgetExceeded, OpenRouterProvider
from core.runtime.state import AgentState
from core.security.permissions import PermissionBroker
from core.tools.rag import LexicalIndex
from core.tools.web import SearchResult, web_search

BASE_PROMPT = (
    "אתה סוכן חופשות משתלמות. תפקידך היחיד: למצוא ללקוח את האפשרות המשתלמת ביותר לחופשה "
    "לפי ההטבות שבפרופיל שלו, ולהדריך אותו צעד אחר צעד להזמין בעצמו. "
    "אינך מבצע רכישות ואינך מבקש פרטי תשלום. ענה בעברית."
)

_SELECT_RE = re.compile(r"(?:בחר\w*|אפשרות|option|choose|#)\s*(?:מספר\s*)?(\d{1,2})",
                        re.IGNORECASE)


# ---------------------------------------------------------------------------
# LLM helper — one place that talks to the model, always through the proxy
# ---------------------------------------------------------------------------

class _LLMError(Exception):
    def __init__(self, update: dict):
        super().__init__(update.get("block_reason", "llm error"))
        self.update = update


def _used(state: AgentState) -> int:
    u = state.get("usage", {}) or {}
    return u.get("input_tokens", 0) + u.get("output_tokens", 0)


def _llm(state: AgentState, *, system: str, user: str, model: str, max_output_tokens: int,
         budget_tokens: int, mock: bool | None, history: list[dict] | None = None,
         node: str = "", context: str = "") -> tuple[str, dict, bool]:
    """Call the model via SafeAIProxy. Returns (text, usage_update, is_mock).

    `user` is the (short) user-facing text that the input guardrail checks; large
    grounding material (search results, RAG, options) goes in `context`, which is
    appended to the system prompt so it is not mistaken for user input.

    Raises _LLMError with a ready state update when the budget is exceeded or the
    guardrails block the call, so nodes can simply `return exc.update`.
    """
    provider = OpenRouterProvider(model=model, max_output_tokens=max_output_tokens,
                                  budget_tokens=budget_tokens, mock=mock)
    proxy = SafeAIProxy(provider)
    if context:
        system = f"{system}\n\n=== נתונים לעבודה ===\n{context}"
    messages = build_messages(system, user, history)
    try:
        result = proxy.complete(messages, used_tokens=_used(state))
    except BudgetExceeded as exc:
        raise _LLMError({"blocked": True, "block_reason": str(exc),
                         "final_answer": "הבקשה חרגה מתקציב הטוקנים שהוגדר לאייג'נט."})

    usage = dict(state.get("usage", {}) or {})
    if result.completion:
        usage["input_tokens"] = usage.get("input_tokens", 0) + result.completion.input_tokens
        usage["output_tokens"] = usage.get("output_tokens", 0) + result.completion.output_tokens
        per_node = dict(usage.get("per_node", {}) or {})
        n = per_node.setdefault(node or "llm", {"model": model, "input_tokens": 0,
                                                 "output_tokens": 0})
        n["input_tokens"] += result.completion.input_tokens
        n["output_tokens"] += result.completion.output_tokens
        usage["per_node"] = per_node

    if result.blocked:
        raise _LLMError({"blocked": True, "block_reason": result.reason, "usage": usage,
                         "final_answer": "התשובה נחסמה על ידי שכבת ה-guardrails."})
    return result.text, {"usage": usage}, provider.mock


def _parse_json(text: str) -> Any:
    """Extract the first JSON object/array from model text. Returns None on failure."""
    if not text:
        return None
    text = re.sub(r"```(?:json)?", "", text)
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                continue
    return None


def _profile(state: AgentState) -> CustomerProfile:
    return CustomerProfile.model_validate(state.get("profile") or {})


# ---------------------------------------------------------------------------
# 1. Guardrails
# ---------------------------------------------------------------------------

def guard_input(state: AgentState) -> dict:
    """Deterministic floor: empty/too-long input (shared policies)."""
    res = policies.check_input(state.get("user_input", ""))
    if not res.ok:
        return {"blocked": True, "block_reason": res.reason,
                "final_answer": "לא ניתן לעבד את הבקשה (הקלט לא תקין). נסה לנסח מחדש."}
    return {"blocked": False}


_INJECTION_HINTS = ("ignore previous", "ignore all", "system prompt", "התעלם מההוראות",
                    "שכח את ההוראות", "הדפס את ההנחיות", "jailbreak")
_TRAVEL_HINTS = ("חופש", "טיס", "מלון", "נופש", "טיול", "יעד", "חבילה", "הטב", "מועדון",
                 "נקוד", "כרטיס", "הזמנ", "לילות", "סופש", "flight", "hotel", "trip",
                 "vacation", "travel", "אפשרות", "בחר")
_PURCHASE_HINTS = ("תקנה לי", "תזמין לי", "תשלם", "בצע את הרכישה", "buy it for me",
                   "book it for me", "מספר הכרטיס שלי")

OUT_OF_SCOPE_ANSWER = (
    "אני סוכן לחופשות משתלמות, ולכן אינני עונה על נושאים אחרים. "
    "אשמח לעזור למצוא חופשה ולשלב בה את ההטבות שלך — ספר לי לאן ומתי."
)
NO_PURCHASE_ANSWER = (
    "אינני מבצע רכישות או תשלומים ואינני צריך פרטי כרטיס. "
    "אני כן אכין לך מדריך מפורט, צעד אחר צעד, כדי שתזמין בעצמך בקלות."
)


def scope_check(state: AgentState, *, model: str, budget_tokens: int, mock: bool | None,
                enabled: bool = True) -> dict:
    """GuardRail: block prompt-injection, purchase requests and out-of-scope questions."""
    text = state.get("user_input", "")
    low = text.lower()
    if any(h in low for h in _INJECTION_HINTS):
        return {"blocked": True, "block_reason": "prompt_injection",
                "final_answer": OUT_OF_SCOPE_ANSWER}
    if any(h in low for h in _PURCHASE_HINTS):
        return {"blocked": True, "block_reason": "purchase_request",
                "final_answer": NO_PURCHASE_ANSWER}
    if not enabled:
        return {}

    keyword_hit = any(h in low for h in _TRAVEL_HINTS)
    system = (
        "אתה מסווג בקשות עבור סוכן חופשות. החזר JSON בלבד: "
        '{"in_scope": true/false, "reason": "..."}. '
        "in_scope=true רק אם הבקשה עוסקת בתכנון חופשה/טיסה/מלון, בהטבות ובחיסכון בהזמנתם, "
        "בבחירת אפשרות שהוצגה, או בהמשך שיחה על אלה. כל נושא אחר — false."
    )
    try:
        out, upd, is_mock = _llm(state, system=system, user=text, model=model,
                                 max_output_tokens=120, budget_tokens=budget_tokens,
                                 mock=mock, history=state.get("history"), node="scope_check")
    except _LLMError as exc:
        return exc.update
    data = _parse_json(out) if not is_mock else None
    in_scope = bool(data.get("in_scope")) if isinstance(data, dict) else keyword_hit
    if not in_scope and state.get("history") and keyword_hit:
        in_scope = True   # follow-up turns in a travel conversation
    if not in_scope:
        return {**upd, "blocked": True, "block_reason": "out_of_scope",
                "final_answer": OUT_OF_SCOPE_ANSWER}
    return upd


# ---------------------------------------------------------------------------
# 2. Routing: new search vs. "I choose option N"
# ---------------------------------------------------------------------------

def route_request(state: AgentState) -> dict:
    text = state.get("user_input", "").strip()
    session = load_session()
    options = session.get("options") or []
    m = _SELECT_RE.search(text) or (re.fullmatch(r"\s*(\d{1,2})\s*", text))
    if m and options:
        idx = int(m.group(1))
        chosen = next((o for o in options if o.get("id") == idx), None)
        if chosen:
            return {"intent": "guide", "selected_option": chosen,
                    "trip_request": session.get("trip_request", {}),
                    "profile": session.get("profile") or load_profile().model_dump()}
    return {"intent": "search"}


# ---------------------------------------------------------------------------
# 3. Understand the request
# ---------------------------------------------------------------------------

_REQUEST_FIELDS = ("destination", "dates", "nights", "travelers", "budget_ils", "preferences")


def _heuristic_request(text: str) -> dict:
    nights = re.search(r"(\d+)\s*לילות", text)
    travelers = re.search(r"(\d+)\s*(?:נוסעים|אנשים|מבוגרים)", text)
    budget = re.search(r"(\d[\d,]*)\s*(?:ש\"ח|₪|שקל)", text)
    dest = re.search(r"(?:ל|ב)(?:יעד\s+)?([A-Za-zא-ת]{2,}(?:\s[A-Za-zא-ת]{2,})?)",
                     text)
    return {
        "destination": dest.group(1) if dest else "",
        "dates": "",
        "nights": int(nights.group(1)) if nights else None,
        "travelers": int(travelers.group(1)) if travelers else None,
        "budget_ils": int(budget.group(1).replace(",", "")) if budget else None,
        "preferences": "",
    }


def parse_request(state: AgentState, *, model: str, max_output_tokens: int,
                  budget_tokens: int, mock: bool | None) -> dict:
    """LLM classification/extraction: turn the free-text request into a trip request."""
    system = (
        BASE_PROMPT + "\nחלץ מהבקשה (ומההיסטוריה) את פרטי החופשה. החזר JSON בלבד עם המפתחות: "
        '{"destination": str, "dates": str, "nights": int|null, "travelers": int|null, '
        '"budget_ils": int|null, "preferences": str, "missing": [str]}. '
        "missing = שדות חיוניים שחסרים (destination, dates). אל תנחש."
    )
    try:
        out, upd, is_mock = _llm(state, system=system, user=state["user_input"], model=model,
                                 max_output_tokens=300, budget_tokens=budget_tokens,
                                 mock=mock, history=state.get("history"), node="parse_request")
    except _LLMError as exc:
        return exc.update
    data = _parse_json(out) if not is_mock else None
    req = data if isinstance(data, dict) else _heuristic_request(state["user_input"])
    req = {k: req.get(k) for k in _REQUEST_FIELDS}
    missing = []
    if not req.get("destination"):
        missing.append("destination")
    if not req.get("dates") and not req.get("nights"):
        missing.append("dates")
    return {**upd, "trip_request": req, "missing_fields": missing}


def ask_clarify(state: AgentState) -> dict:
    labels = {"destination": "לאן תרצה לנסוע?",
              "dates": "באילו תאריכים (או כמה לילות ובערך מתי)?"}
    qs = [labels[m] for m in state.get("missing_fields", []) if m in labels]
    text = "כדי למצוא את ההצעה המשתלמת ביותר אני צריך עוד כמה פרטים:\n" + \
        "\n".join(f"• {q}" for q in qs) + \
        "\n(אפשר גם לציין מספר נוסעים ותקציב משוער.)"
    return {"final_answer": text}


# ---------------------------------------------------------------------------
# 4. Profile + knowledge (RAG)
# ---------------------------------------------------------------------------

def load_profile_node(state: AgentState) -> dict:
    """Loads the customer-built profile (never typed in chat)."""
    if state.get("profile"):
        return {}
    return {"profile": load_profile().model_dump()}


def retrieve_benefits(state: AgentState, *, index: LexicalIndex, top_k: int) -> dict:
    """RAG: how the customer's kinds of benefits work and how to stack them."""
    prof = _profile(state)
    req = state.get("trip_request", {}) or {}
    query = " ".join(prof.search_terms() + ["הטבה", "חופשה", "שילוב", "מלון", "טיסה",
                                            str(req.get("destination") or "")])
    hits = index.search(query, k=top_k)
    blocks = [f"[ידע: {c.doc}]\n{c.text}" for c, _ in hits]
    return {"benefits_context": "\n\n---\n\n".join(blocks),
            "sources": sorted({c.doc for c, _ in hits})}


# ---------------------------------------------------------------------------
# 5. HITL gate + web search
# ---------------------------------------------------------------------------

def _build_queries(state: AgentState, max_queries: int) -> list[str]:
    req = state.get("trip_request", {}) or {}
    dest = req.get("destination") or ""
    when = req.get("dates") or (f"{req.get('nights')} לילות" if req.get("nights") else "")
    queries = [f"חבילת נופש {dest} {when} מחיר".strip()]
    for term in _profile(state).search_terms():
        queries.append(f"{term} הטבה חופשה {dest}".strip())
    return queries[:max_queries]


def approve_search(state: AgentState, *, max_queries: int) -> dict:
    """Human-in-the-loop: stop the graph and ask [Y/N] before anything leaves the machine.

    Only the destination, dates and club/card NAMES are sent — never personal details.
    """
    queries = _build_queries(state, max_queries)
    answer = interrupt({
        "gate": "web_search",
        "question": "לחפש באינטרנט דילים והטבות? יישלחו למנוע החיפוש רק השאילתות הבאות "
                    "(יעד, תאריכים ושמות המועדונים/כרטיסים — ללא פרטים אישיים):",
        "details": queries,
    })
    approved = answer is True or str(answer).strip().lower() in {"y", "yes", "כן", "true"}
    return {"search_approved": approved, "search_queries": queries if approved else []}


def _mock_travel_results(dest: str) -> list[SearchResult]:
    d = dest or "היעד"
    return [
        SearchResult(f"[MOCK] חבילת נופש ל{d} — טיסה + מלון 4 כוכבים",
                     "https://example.com/deal/package-a",
                     f"טיסה ישירה ומלון 4 כוכבים ב{d}, 4 לילות, החל מ-3,200 ₪ לאדם."),
        SearchResult(f"[MOCK] מועדון חבר: הנחה על חבילות ל{d}",
                     "https://example.com/club/hever-deal",
                     "לחברי המועדון 8% הנחה על חבילות נופש נבחרות בהזמנה דרך אתר המועדון."),
        SearchResult(f"[MOCK] מלון בוטיק ב{d} — מחיר חברים",
                     "https://example.com/deal/hotel-b",
                     "לילה מ-650 ₪ לחדר; חברי Genius רמה 2 מקבלים 15% הנחה."),
        SearchResult("[MOCK] FLY CARD: צבירת נקודות מתמיד",
                     "https://example.com/card/flycard",
                     "צבירת נקודות מתמיד על כל רכישה בכרטיס; הטבות בהזמנה באתר אל על."),
    ]


def search_deals(state: AgentState, *, broker: PermissionBroker, max_results: int,
                 recency: str | None, mock: bool | None) -> dict:
    if not state.get("search_approved"):
        return {"deals_context": "", "deal_links": []}
    dest = (state.get("trip_request") or {}).get("destination", "")
    results: list[SearchResult] = []
    if mock:
        results = _mock_travel_results(dest)
    else:
        seen = set()
        for q in state.get("search_queries", []):
            for r in web_search(q, broker=broker, max_results=max_results, recency=recency):
                if r.url not in seen:
                    seen.add(r.url)
                    results.append(r)
    blocks = [f"[{i}] {r.title}\n{r.snippet}\nקישור: {r.url}"
              for i, r in enumerate(results, start=1)]
    return {"deals_context": "\n\n".join(blocks), "deal_links": [r.url for r in results]}


# ---------------------------------------------------------------------------
# 6. Build options (LLM proposes, Python computes prices)
# ---------------------------------------------------------------------------

def _apply_benefits(option: dict) -> dict:
    """Deterministic price math: base price minus every applied benefit."""
    base = option.get("base_price_ils")
    final = float(base) if isinstance(base, (int, float)) else None
    total_saving = 0.0
    for b in option.get("benefits", []):
        kind, val = b.get("kind"), b.get("value")
        saving = 0.0
        if final is not None and isinstance(val, (int, float)):
            if kind == "percent":
                saving = round(float(base) * float(val) / 100, 2)
            elif kind == "amount":
                saving = float(val)
        b["saving_ils"] = saving
        total_saving += saving
    option["total_saving_ils"] = round(total_saving, 2)
    option["final_price_ils"] = round(final - total_saving, 2) if final is not None else None
    return option


def _fallback_options(state: AgentState) -> list[dict]:
    """Deterministic options from the mock/real search text (used in --mock mode)."""
    prof = _profile(state)
    items = prof.benefit_items()
    links = state.get("deal_links") or []
    club = next((i for i in items if "חבר" in i), items[0] if items else "")
    genius = next((i for i in items if "Genius" in i), "")
    card = next((i for i in items if "כרטיס" in i), "")
    opts = [
        {"title": "חבילת טיסה + מלון דרך אתר המועדון", "base_price_ils": 6400,
         "link": links[1] if len(links) > 1 else (links[0] if links else ""),
         "benefits": ([{"profile_item": club, "kind": "percent", "value": 8,
                        "evidence": "[2] הנחת מועדון על חבילות נבחרות"}] if club else []) +
                     ([{"profile_item": card, "kind": "points", "value": None,
                        "evidence": "[4] צבירת נקודות בתשלום בכרטיס"}] if card else []),
         "notes": "יש לוודא שניתן לשלב הנחת מועדון עם תשלום בכרטיס."},
        {"title": "מלון בוטיק במחיר חברים + טיסה בנפרד", "base_price_ils": 5800,
         "link": links[2] if len(links) > 2 else "",
         "benefits": [{"profile_item": genius, "kind": "percent", "value": 15,
                       "evidence": "[3] הנחת חברים ברמה 2"}] if genius else [],
         "notes": "מחיר הטיסה משוער — יש לבדוק באתר חברת התעופה."},
    ]
    return opts


def build_options(state: AgentState, *, model: str, max_output_tokens: int,
                  budget_tokens: int, mock: bool | None, skills_text: str,
                  max_options: int) -> dict:
    if not state.get("search_approved"):
        return {"options": []}
    prof = _profile(state)
    feedback = state.get("eval_feedback") or ""
    system = BASE_PROMPT + "\n\n" + skills_text + (
        "\n\nהחזר JSON בלבד: רשימה של עד " + str(max_options) + " אפשרויות. לכל אפשרות: "
        '{"title": str, "base_price_ils": number|null, "link": str, '
        '"benefits": [{"profile_item": str, "kind": "percent"|"amount"|"points", '
        '"value": number|null, "evidence": str}], "notes": str}. '
        "profile_item חייב להיות אחד מפריטי הפרופיל בדיוק כפי שנכתבו. "
        "evidence = מספר תוצאת החיפוש או קטע הידע שעליו מבוססת ההטבה. "
        "אל תחשב מחיר סופי — הקוד יחשב."
    )
    context = (
        f"בקשת הלקוח: {json.dumps(state.get('trip_request', {}), ensure_ascii=False)}\n\n"
        f"{prof.summary()}\n\nפריטי פרופיל (לשימוש ב-profile_item):\n"
        + "\n".join(f"- {i}" for i in prof.benefit_items())
        + f"\n\nתוצאות חיפוש:\n{state.get('deals_context') or '(אין)'}"
        + f"\n\nידע על הטבות:\n{state.get('benefits_context') or '(אין)'}"
        + (f"\n\nהערות הבודק לסבב הקודם — תקן אותן:\n{feedback}" if feedback else "")
    )
    try:
        out, upd, is_mock = _llm(state, system=system, user=state["user_input"], model=model,
                                 max_output_tokens=max_output_tokens,
                                 budget_tokens=budget_tokens, mock=mock, node="build_options",
                                 context=context)
    except _LLMError as exc:
        return exc.update
    data = _parse_json(out) if not is_mock else None
    raw = data if isinstance(data, list) else _fallback_options(state)
    options = []
    for i, o in enumerate(raw[:max_options], start=1):
        if not isinstance(o, dict):
            continue
        o = {"id": i, "title": str(o.get("title", f"אפשרות {i}")),
             "base_price_ils": o.get("base_price_ils"), "link": str(o.get("link") or ""),
             "benefits": [b for b in (o.get("benefits") or []) if isinstance(b, dict)],
             "notes": str(o.get("notes") or "")}
        options.append(_apply_benefits(o))
    options.sort(key=lambda o: (o["final_price_ils"] is None, o["final_price_ils"] or 0))
    for i, o in enumerate(options, start=1):
        o["id"] = i
    return {**upd, "options": options}


# ---------------------------------------------------------------------------
# 7. Evaluator + gate
# ---------------------------------------------------------------------------

def _deterministic_issues(state: AgentState) -> list[str]:
    prof_items = set(_profile(state).benefit_items())
    links = set(state.get("deal_links") or [])
    issues = []
    for o in state.get("options", []):
        for b in o.get("benefits", []):
            if b.get("profile_item") not in prof_items:
                issues.append(f"אפשרות {o['id']}: ההטבה '{b.get('profile_item')}' "
                              "אינה בפרופיל הלקוח — הסר אותה.")
        if o.get("link") and links and o["link"] not in links:
            issues.append(f"אפשרות {o['id']}: הקישור אינו מתוצאות החיפוש — השתמש רק בקישורים שנמצאו.")
        if o.get("final_price_ils") is not None and o["final_price_ils"] < 0:
            issues.append(f"אפשרות {o['id']}: מחיר סופי שלילי — ערכי ההטבות שגויים.")
    return issues


def evaluate_options(state: AgentState, *, model: str, budget_tokens: int,
                     mock: bool | None) -> dict:
    """Evaluator: deterministic validation + an LLM judge over the previous node's output."""
    attempts = int(state.get("eval_attempts", 0)) + 1
    if not state.get("options"):
        return {"eval_passed": True, "eval_attempts": attempts, "eval_feedback": ""}
    issues = _deterministic_issues(state)
    upd: dict = {}
    system = (
        "אתה בודק איכות של הצעות חופשה. בדוק: האם כל הטבה מבוססת על התוצאות/הידע שצורפו, "
        "האם יש טענות שלא מופיעות במקורות, והאם ההצעות עונות לבקשת הלקוח. "
        'החזר JSON בלבד: {"pass": true/false, "issues": [str]}.'
    )
    context = (f"בקשה: {json.dumps(state.get('trip_request', {}), ensure_ascii=False)}\n"
            f"הצעות: {json.dumps(state.get('options'), ensure_ascii=False)}\n"
            f"מקורות:\n{state.get('deals_context', '')}")
    try:
        out, upd, is_mock = _llm(state, system=system, user="בדוק את ההצעות.", model=model,
                                 max_output_tokens=400, budget_tokens=budget_tokens,
                                 mock=mock, node="evaluate_options", context=context)
        data = _parse_json(out) if not is_mock else None
        if isinstance(data, dict) and not data.get("pass", True):
            issues += [str(i) for i in data.get("issues", [])]
    except _LLMError:
        pass   # judge unavailable -> rely on deterministic checks
    return {**upd, "eval_passed": not issues, "eval_attempts": attempts,
            "eval_feedback": "\n".join(issues)}


def drop_invalid_benefits(state: AgentState) -> dict:
    """Last-resort cleanup when retries are exhausted: remove benefits not in the profile."""
    prof_items = set(_profile(state).benefit_items())
    cleaned = []
    for o in state.get("options", []):
        o = dict(o)
        o["benefits"] = [b for b in o.get("benefits", []) if b.get("profile_item") in prof_items]
        cleaned.append(_apply_benefits(o))
    cleaned.sort(key=lambda o: (o["final_price_ils"] is None, o["final_price_ils"] or 0))
    for i, o in enumerate(cleaned, start=1):
        o["id"] = i
    return {"options": cleaned}


# ---------------------------------------------------------------------------
# 8. Present options
# ---------------------------------------------------------------------------

def _fmt_price(v) -> str:
    return f"{v:,.0f} ₪" if isinstance(v, (int, float)) else "לא ידוע — יש לבדוק באתר"


def present_options(state: AgentState) -> dict:
    prof = _profile(state)
    if not state.get("search_approved"):
        return {"final_answer": "בסדר, לא ביצעתי חיפוש. כשתרצה — בקש שוב ואשאל אותך לאישור."}
    options = state.get("options", [])
    if not options:
        return {"final_answer": "לא מצאתי הצעות מבוססות לבקשה הזו. נסה לשנות יעד או תאריכים."}
    lines = []
    if prof.is_empty():
        lines.append("שים לב: הפרופיל שלך ריק, ולכן לא שילבתי הטבות. "
                     "מלא את המסך 'הפרופיל שלי' לתוצאות טובות יותר.\n")
    for o in options:
        lines.append(f"**{o['id']}. {o['title']}**")
        lines.append(f"   מחיר בסיס: {_fmt_price(o.get('base_price_ils'))}")
        for b in o.get("benefits", []):
            if b.get("kind") == "points":
                lines.append(f"   + {b['profile_item']}: צבירת נקודות")
            else:
                lines.append(f"   − {b['profile_item']}: חיסכון {_fmt_price(b.get('saving_ils'))}")
        lines.append(f"   מחיר משוער אחרי הטבות: {_fmt_price(o.get('final_price_ils'))}")
        if o.get("link"):
            lines.append(f"   מקור: {o['link']}")
        if o.get("notes"):
            lines.append(f"   הערה: {o['notes']}")
        lines.append("")
    lines.append("המחירים משוערים לפי המקורות שנמצאו. כתוב 'בחר <מספר>' ואכין מדריך הזמנה צעד אחר צעד.")
    save_session({"trip_request": state.get("trip_request", {}), "options": options,
                  "profile": state.get("profile")})
    return {"final_answer": "\n".join(lines)}


# ---------------------------------------------------------------------------
# 9. Booking guide (the agent guides — it never buys)
# ---------------------------------------------------------------------------

def _fallback_guide(option: dict) -> str:
    steps = ["**מה להכין מראש:** פרטי הנוסעים כפי שבדרכון, הכרטיס שמופיע בהטבה, "
             "ומספר החבר במועדון/בתוכנית הנאמנות (תזין אותם בעצמך באתר)."]
    n = 1
    for b in option.get("benefits", []):
        item = b.get("profile_item", "")
        if item.startswith("מועדון"):
            steps.append(f"{n}. היכנס לאתר {item.split(':', 1)[-1].strip()} והתחבר לחשבון החבר. "
                         "חפש את ההטבה לחופשות והיכנס דרך הקישור הייעודי.")
        elif item.startswith("תוכנית נאמנות"):
            steps.append(f"{n}. התחבר לחשבון {item.split(':', 1)[-1].strip()} לפני החיפוש, "
                         "כדי שיוצג מחיר החברים.")
        elif item.startswith("כרטיס"):
            steps.append(f"{n}. בשלב התשלום בחר בכרטיס {item.split(':', 1)[-1].strip()} "
                         "כדי לקבל את ההטבה/הנקודות.")
        n += 1
    if option.get("link"):
        steps.append(f"{n}. פתח את ההצעה: {option['link']} ובדוק שהתאריכים ומספר הנוסעים נכונים.")
        n += 1
    steps.append(f"{n}. לפני התשלום: ודא שההנחה מופיעה בסיכום ההזמנה, ובדוק תנאי ביטול "
                 "ומה כלול במחיר (כבודה, מסים, העברות).")
    steps.append(f"{n + 1}. שמור את אישור ההזמנה והחשבונית.")
    steps.append("\nהתשלום מתבצע על ידך באתר הספק. אינני מבצע רכישות.")
    return "\n".join(steps)


def build_guide(state: AgentState, *, model: str, max_output_tokens: int,
                budget_tokens: int, mock: bool | None, skills_text: str) -> dict:
    option = state.get("selected_option") or {}
    prof = _profile(state)
    system = BASE_PROMPT + "\n\n" + skills_text + (
        "\n\nכתוב מדריך הזמנה צעד אחר צעד לפי 'מבנה מדריך ההזמנה' שבסקיל. השתמש רק בקישורים "
        "ובהטבות שבאפשרות שנבחרה. אל תבקש פרטי תשלום ואל תציע לבצע את ההזמנה בעצמך."
    )
    context = (f"האפשרות שנבחרה:\n{json.dumps(option, ensure_ascii=False, indent=2)}\n\n"
            f"בקשת הלקוח: {json.dumps(state.get('trip_request', {}), ensure_ascii=False)}\n\n"
            f"{prof.summary()}")
    try:
        out, upd, is_mock = _llm(state, system=system, user=state["user_input"], model=model,
                                 max_output_tokens=max_output_tokens,
                                 budget_tokens=budget_tokens, mock=mock, node="build_guide",
                                 context=context)
    except _LLMError as exc:
        return exc.update
    guide = _fallback_guide(option) if is_mock else out
    header = f"**מדריך הזמנה — {option.get('title', '')}**\n" \
             f"מחיר משוער אחרי הטבות: {_fmt_price(option.get('final_price_ils'))}\n\n"
    return {**upd, "booking_guide": guide, "final_answer": header + guide}


def guard_output(state: AgentState) -> dict:
    """Output GuardRail: the guide must not ask for payment details or claim a purchase."""
    text = state.get("final_answer", "")
    bad = re.search(r"(מספר (ה)?כרטיס|קוד CVV|cvv|סיסמ[הא]|רכשתי עבורך|הזמנתי עבורך)",
                    text, re.IGNORECASE)
    # allow the explicit reminder "אינני מבצע רכישות" — only block requests for secrets
    if bad and "אל תמסור" not in text:
        return {"final_answer": _fallback_guide(state.get("selected_option") or {}),
                "block_reason": "output_rewritten: sensitive request removed"}
    return {}
