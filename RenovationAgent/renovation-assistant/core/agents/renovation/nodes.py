"""Node functions for the renovation agent.

Flow (see graph.py):
    guard_input -> classify -> one of four routes
      knowledge:    retrieve_knowledge -> (kb good enough? answer : web_fallback -> answer)
      price:        search_prices -> extract_prices -> evaluate_prices
                      -> (no valid offers & retries left? search_prices : compose_prices)
      excluded:     excluded_notice   (flooring / wall cladding: fixed text, never prices)
      out_of_scope: refuse

Every node returns a partial state update. All model I/O goes through SafeAIProxy.
Model failures never crash the run: they become a clear Hebrew error in final_answer.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urlparse

import httpx

from core.guardrails import policies
from core.guardrails.safeai_proxy import SafeAIProxy
from core.memory.short_term import build_messages
from core.providers.openrouter import BudgetExceeded, OpenRouterProvider
from core.runtime.state import AgentState
from core.security.permissions import PermissionBroker
from core.tools.rag import LexicalIndex
from core.tools.web import SearchResult, web_search

# --------------------------------------------------------------------------------------
# fixed texts
# --------------------------------------------------------------------------------------

EXCLUDED_NOTICE = (
    "בתחום הריצוף וחיפוי הקירות אני לא מציג מחירים. המחירים שמופיעים ברשת בקטגוריות האלה "
    "הם לרוב לא אמינים: הם תלויים בסדרה, בגודל, בכמות, בפחת ובהובלה, ומשתנים מאוד בין "
    "חנויות.\n\nמומלץ לבקר בחנות פיזית, לראות את החומר מקרוב ולקבל הצעת מחיר מסודרת.\n\n"
    "אשמח לעזור בכל מוצר שיפוץ אחר, למשל אמבטיות, ברזים, כיורים, ארונות אמבטיה, גבס, "
    "כרכובים, דשא סינטטי או מזגנים."
)

OUT_OF_SCOPE = (
    "אני עוזר שיפוץ, ולכן אני יכול לעזור רק בשאלות על שיפוץ הבית: מוצרים, חומרים, טיפים "
    "והשוואת מחירים. אשמח לעזור אם יש לך שאלה בנושא הזה."
)

NO_KB_ANSWER = "NO_KB_ANSWER"

SYSTEM_BASE = (
    "אתה עוזר שיפוץ ביתי בישראל. אתה עונה בעברית פשוטה, קצרה ומעשית. "
    "אתה עונה רק על סמך המידע שסופק לך, ולא ממציא מחירים, חנויות או קישורים."
)

# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------

_PRICE_RE = re.compile(
    r"(?:₪\s*(?P<a>\d[\d,]*(?:\.\d+)?))|(?:(?P<b>\d[\d,]*(?:\.\d+)?)\s*(?:₪|ש\"ח|ש״ח|שח|שקלים|שקל|ILS|NIS))"
)


def _contains_any(text: str, words: list[str]) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


def _to_number(raw: str) -> float | None:
    try:
        return float(str(raw).replace(",", "").replace("₪", "").strip())
    except (TypeError, ValueError):
        return None


def _prices_in(text: str) -> list[float]:
    out = []
    for m in _PRICE_RE.finditer(text or ""):
        n = _to_number(m.group("a") or m.group("b"))
        if n is not None:
            out.append(n)
    return out


def _domain(url: str) -> str:
    host = urlparse(url).hostname or url
    return host[4:] if host.startswith("www.") else host


def _system(skills_text: str, extra: str = "") -> str:
    parts = [SYSTEM_BASE]
    if extra:
        parts.append(extra)
    if skills_text:
        parts.append(skills_text)
    return "\n\n".join(parts)


def _provider(model: str, max_output_tokens: int, budget_tokens: int,
              mock: bool | None) -> OpenRouterProvider:
    return OpenRouterProvider(model=model, max_output_tokens=max_output_tokens,
                              budget_tokens=budget_tokens, mock=mock)


def _used(state: AgentState) -> int:
    u = state.get("usage", {}) or {}
    return u.get("input_tokens", 0) + u.get("output_tokens", 0)


def _add_usage(state: AgentState, node: str, model: str, completion) -> dict:
    """Return {usage, usage_by_node} updated with one provider call."""
    usage = dict(state.get("usage", {}) or {})
    by_node = dict(state.get("usage_by_node", {}) or {})
    if completion is not None:
        usage["input_tokens"] = usage.get("input_tokens", 0) + completion.input_tokens
        usage["output_tokens"] = usage.get("output_tokens", 0) + completion.output_tokens
        prev = by_node.get(node, {"model": model, "input_tokens": 0, "output_tokens": 0})
        prev["input_tokens"] += completion.input_tokens
        prev["output_tokens"] += completion.output_tokens
        by_node[node] = prev
    return {"usage": usage, "usage_by_node": by_node}


def _http_error_text(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 401:
            return "מפתח OpenRouter לא תקין (401). בדוק את OPENROUTER_API_KEY."
        if code == 402:
            return "אין מספיק קרדיט בחשבון OpenRouter (402)."
        if code == 404:
            return "המודל שהוגדר ב-agent.yaml לא קיים ב-OpenRouter (404)."
        if code == 429:
            return "חריגה ממכסת הבקשות של OpenRouter (429). נסה שוב מאוחר יותר או החלף מודל."
        return f"שגיאה מספק המודל (HTTP {code})."
    if isinstance(exc, httpx.TimeoutException):
        return "ספק המודל לא הגיב בזמן (timeout). נסה שוב."
    if isinstance(exc, httpx.TransportError):
        return "אין חיבור לספק המודל. בדוק את החיבור לאינטרנט."
    return f"שגיאה לא צפויה: {exc}"


def _ask(state: AgentState, node: str, *, model: str, max_output_tokens: int,
         budget_tokens: int, mock: bool | None, system: str, user: str,
         with_history: bool = True) -> tuple[str | None, dict, str | None]:
    """One guarded LLM call. Returns (text | None, state-update, error | None)."""
    proxy = SafeAIProxy(_provider(model, max_output_tokens, budget_tokens, mock))
    messages = build_messages(system, user, state.get("history") if with_history else None)
    try:
        result = proxy.complete(messages, used_tokens=_used(state))
    except BudgetExceeded as exc:
        return None, {}, f"הבקשה חרגה מתקציב הטוקנים שהוגדר לסוכן ({exc})."
    except Exception as exc:  # provider/network failure -> clear message, not a crash
        return None, {}, _http_error_text(exc)

    update = _add_usage(state, node, model, result.completion)
    if result.blocked:
        return None, update, f"התשובה נחסמה על ידי שכבת ההגנה ({result.reason})."
    return result.text, update, None


def _parse_json(text: str):
    """Pull the first JSON object/array out of a model reply (tolerates ``` fences)."""
    if not text:
        return None
    cleaned = re.sub(r"```(?:json)?", "", text).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start:end + 1])
            except json.JSONDecodeError:
                continue
    return None


# --------------------------------------------------------------------------------------
# guard + classify
# --------------------------------------------------------------------------------------

def guard_input(state: AgentState) -> dict:
    res = policies.check_input(state.get("user_input", ""))
    if not res.ok:
        return {"blocked": True, "block_reason": res.reason,
                "final_answer": "לא ניתן לעבד את הבקשה (הקלט ריק או ארוך מדי). נסה לנסח מחדש."}
    return {"blocked": False}


_CLASSIFY_PROMPT = (
    "סווג את הבקשה האחרונה של המשתמש לאחת מהקטגוריות:\n"
    "- price: המשתמש רוצה מחיר, השוואת מחירים או איפה לקנות מוצר שיפוץ.\n"
    "- knowledge: שאלה מקצועית על שיפוץ הבית (חומרים, התאמה, התקנה, תחזוקה, עיצוב, מגמות).\n"
    "- excluded: הנושא המרכזי הוא ריצוף או חיפוי קירות (אריחים, פרקט, קרמיקה, פורצלן).\n"
    "- out_of_scope: כל דבר שאינו שיפוץ הבית.\n"
    "קח בחשבון את השיחה הקודמת (שאלת המשך כמו 'וכמה זה עולה?' מתייחסת למוצר הקודם).\n"
    "אם הסיווג price, כתוב ב-product את שם המוצר לחיפוש בקצרה (2–5 מילים, בלי מילים כמו "
    "'מחיר' או 'זול').\n"
    'החזר JSON בלבד: {"route": "...", "product": "..."}'
)


def _strip_price_words(text: str, price_kws: list[str]) -> str:
    out = text
    for w in sorted(price_kws, key=len, reverse=True):
        out = out.replace(w, " ")
    out = re.sub(r"[?!.,:;]", " ", out)
    return re.sub(r"\s+", " ", out).strip()


def _heuristic_route(text: str, price_kws: list[str], reno_kws: list[str]) -> str:
    if _contains_any(text, price_kws):
        return "price"
    if _contains_any(text, reno_kws):
        return "knowledge"
    return "out_of_scope"


def classify(state: AgentState, *, model: str, budget_tokens: int, mock: bool | None,
             excluded_kws: list[str], price_kws: list[str], reno_kws: list[str],
             product_kws: list[str]) -> dict:
    """Gate + LLM classifier.

    1. Deterministic gate: flooring / cladding words with no in-scope product -> excluded.
    2. LLM classifier (JSON). 3. Keyword heuristic if the LLM is unavailable or unparsable.
    """
    text = state["user_input"].strip()
    mentions_excluded = _contains_any(text, excluded_kws)
    # "bathtub without breaking the tiles" is about a bathtub: only gate when no in-scope
    # product is named; otherwise the LLM decides (it also knows the 'excluded' label).
    if mentions_excluded and not _contains_any(text, product_kws):
        return {"route": "excluded"}

    route, product = None, ""
    provider_is_mock = _provider(model, 120, budget_tokens, mock).mock
    if not provider_is_mock:
        reply, update, err = _ask(state, "classify", model=model, max_output_tokens=120,
                                  budget_tokens=budget_tokens, mock=mock,
                                  system=_CLASSIFY_PROMPT, user=text)
        data = _parse_json(reply or "") if not err else None
        if isinstance(data, dict) and data.get("route") in {
                "price", "knowledge", "excluded", "out_of_scope"}:
            route, product = data["route"], (data.get("product") or "").strip()
    else:
        update = {}

    if route is None:
        route = _heuristic_route(text, price_kws, reno_kws)
    if route == "price" and not product:
        product = _strip_price_words(text, price_kws) or text

    out = {"route": route, "product_query": product}
    out.update(update)
    return out


def excluded_notice(state: AgentState) -> dict:
    return {"final_answer": EXCLUDED_NOTICE, "offers": []}


def refuse(state: AgentState) -> dict:
    return {"final_answer": OUT_OF_SCOPE}


# --------------------------------------------------------------------------------------
# knowledge route
# --------------------------------------------------------------------------------------

def retrieve_knowledge(state: AgentState, *, index: LexicalIndex, top_k: int,
                       min_score: float) -> dict:
    from core.agents.renovation.knowledge import expand_query
    hits = index.search(expand_query(state["user_input"]), k=top_k) if index.N else []
    hits = [(c, s) for c, s in hits if s >= min_score]   # drop weak, off-topic chunks
    if not hits:
        return {"kb_hit": False, "retrieved": "", "sources": []}
    blocks, sources = [], []
    for chunk, _score in hits:
        blocks.append(f"[מאגר הידע: {chunk.doc}]\n{chunk.text}")
        if f"מאגר הידע: {chunk.doc}" not in sources:
            sources.append(f"מאגר הידע: {chunk.doc}")
    return {"kb_hit": True, "retrieved": "\n\n".join(blocks), "sources": sources}


_MOCK_KNOWLEDGE = [
    SearchResult(title="[MOCK] מדריך: גבס ירוק לחדרים רטובים",
                 url="https://example.com/mock/green-drywall",
                 snippet="בחדרי רחצה משתמשים בלוח גבס ירוק עמיד רטיבות, בשילוב איטום מתאים."),
    SearchResult(title="[MOCK] איך בוחרים סוללה סמויה למקלחת",
                 url="https://example.com/mock/concealed-mixer",
                 snippet="יש לבחור גוף סמוי תואם לחזית, ולוודא לחץ מים מתאים לפני ההתקנה."),
]


def web_fallback(state: AgentState, *, broker: PermissionBroker, max_results: int,
                 suffix: str, mock: bool | None) -> dict:
    query = f"{state['user_input'].strip()} {suffix}".strip()
    results = (_MOCK_KNOWLEDGE if mock
               else web_search(query, broker=broker, max_results=max_results,
                               recency=None, mock=False))
    blocks = [f"[{i}] {r.title}\n{r.snippet}\nמקור: {r.url}"
              for i, r in enumerate(results, start=1)]
    return {"retrieved": "\n\n".join(blocks), "sources": [r.url for r in results]}


def answer_knowledge(state: AgentState, *, model: str, max_output_tokens: int,
                     budget_tokens: int, mock: bool | None, skills_text: str) -> dict:
    ctx = state.get("retrieved", "")
    question = state["user_input"].strip()
    from_kb = bool(state.get("kb_hit"))
    if ctx:
        user = (f"שאלה: {question}\n\nמידע לביסוס (ענה רק לפיו, וציין בסוף את המקורות):\n{ctx}")
        if from_kb:
            # self-check: lexical retrieval can return a related-but-wrong passage
            user += (f"\n\nאם המידע שלמעלה לא עונה על השאלה, החזר בדיוק את המילה {NO_KB_ANSWER} "
                     "ותו לא.")
    else:
        user = (f"שאלה: {question}\n\n(לא נמצא מידע במאגר הידע וגם לא בחיפוש. אמור זאת בכנות "
                "והצע לנסח את השאלה אחרת. אל תמציא.)")
    text, update, err = _ask(state, "answer_knowledge", model=model,
                             max_output_tokens=max_output_tokens, budget_tokens=budget_tokens,
                             mock=mock, system=_system(skills_text), user=user)
    if err:
        update.update({"error": err, "final_answer": f"⚠️ {err}"})
        return update
    if from_kb and NO_KB_ANSWER in (text or ""):
        # the knowledge base didn't really cover it -> graph routes to web_fallback
        update.update({"kb_hit": False, "final_answer": ""})
        return update
    update.update({"draft_answer": text, "final_answer": text})
    return update


# --------------------------------------------------------------------------------------
# price route
# --------------------------------------------------------------------------------------

def _mock_price_results(product: str) -> list[SearchResult]:
    return [
        SearchResult(title=f"[MOCK] {product} דגם A | חנות לדוגמה 1",
                     url="https://shop-one.example.co.il/item/a",
                     snippet=f"{product} איכותי במחיר מבצע ₪1,290 כולל משלוח."),
        SearchResult(title=f"[MOCK] {product} דגם B | חנות לדוגמה 2",
                     url="https://shop-two.example.co.il/p/b",
                     snippet=f"{product} במחיר 990 ש\"ח. אחריות שנתיים."),
        SearchResult(title=f"[MOCK] מדריך: איך לבחור {product}",
                     url="https://guide.example.co.il/how-to",
                     snippet="טיפים לבחירה נכונה, בלי מחיר."),
    ]


def search_prices(state: AgentState, *, broker: PermissionBroker, max_results: int,
                  suffix: str, mock: bool | None) -> dict:
    attempt = int(state.get("price_attempts", 0)) + 1
    product = state.get("product_query") or state["user_input"]
    # the retry (sent back by the evaluator gate) widens the query
    query = f"{product} {suffix}" if attempt == 1 else f"{product} מחיר בישראל קנייה אונליין"
    results = (_mock_price_results(product) if mock
               else web_search(query, broker=broker, max_results=max_results,
                               recency=None, mock=False))
    # keep results from earlier attempts too
    seen = {r["url"] for r in state.get("search_results", []) or []}
    merged = list(state.get("search_results", []) or [])
    for r in results:
        if r.url not in seen:
            merged.append({"title": r.title, "url": r.url, "snippet": r.snippet})
            seen.add(r.url)
    return {"price_attempts": attempt, "search_results": merged,
            "sources": [r["url"] for r in merged]}


_EXTRACT_PROMPT = (
    "לפניך תוצאות חיפוש. חלץ מהן הצעות מחיר למוצר המבוקש בלבד.\n"
    "כללים: רק מחיר שמופיע במפורש בטקסט של אותה תוצאה. לא להמציא. לא לכלול מוצרים אחרים "
    "או אביזרים נלווים. price הוא מספר בשקלים בלבד.\n"
    'החזר JSON בלבד: [{"title": "...", "store": "...", "price": 0, "url": "..."}]. '
    "אם אין מחירים, החזר []."
)


def _regex_offers(results: list[dict]) -> list[dict]:
    offers = []
    for r in results:
        prices = _prices_in(f"{r['title']} {r['snippet']}")
        if prices:
            offers.append({"title": r["title"], "store": _domain(r["url"]),
                           "price": prices[0], "url": r["url"]})
    return offers


def extract_prices(state: AgentState, *, model: str, budget_tokens: int,
                   mock: bool | None) -> dict:
    results = state.get("search_results", []) or []
    if not results:
        return {"offers": []}
    if _provider(model, 700, budget_tokens, mock).mock:
        return {"offers": _regex_offers(results)}

    listing = "\n\n".join(f"[{i}] {r['title']}\n{r['snippet']}\nurl: {r['url']}"
                          for i, r in enumerate(results, start=1))
    user = f"המוצר המבוקש: {state.get('product_query', '')}\n\nתוצאות:\n{listing}"
    reply, update, err = _ask(state, "extract_prices", model=model, max_output_tokens=700,
                              budget_tokens=budget_tokens, mock=mock,
                              system=_EXTRACT_PROMPT, user=user, with_history=False)
    data = _parse_json(reply or "") if not err else None
    offers = data if isinstance(data, list) else _regex_offers(results)
    update["offers"] = offers
    return update


def evaluate_prices(state: AgentState) -> dict:
    """Evaluator: keep only offers that are grounded in the search results.

    An offer survives only if its URL is one of the results AND its price literally
    appears in that result's text. This blocks hallucinated prices and stray numbers.
    """
    by_url = {r["url"]: r for r in state.get("search_results", []) or []}
    kept, rejected, seen = [], 0, set()
    for o in state.get("offers", []) or []:
        if not isinstance(o, dict):
            rejected += 1
            continue
        url, price = o.get("url", ""), _to_number(o.get("price"))
        src = by_url.get(url)
        if not src or price is None or price < 5 or url in seen:
            rejected += 1
            continue
        if not any(abs(price - p) < 0.01 for p in _prices_in(f"{src['title']} {src['snippet']}")):
            rejected += 1
            continue
        seen.add(url)
        kept.append({"title": (o.get("title") or src["title"]).strip(),
                     "store": (o.get("store") or _domain(url)).strip(),
                     "price": price, "url": url})
    kept.sort(key=lambda x: x["price"])
    return {"offers": kept,
            "eval_notes": f"נשמרו {len(kept)} הצעות, נפסלו {rejected} (לא מבוססות על המקור)."}


def _fmt_price(p: float) -> str:
    return f"₪{p:,.0f}" if float(p).is_integer() else f"₪{p:,.2f}"


def compose_prices(state: AgentState, *, model: str, max_output_tokens: int,
                   budget_tokens: int, mock: bool | None, skills_text: str) -> dict:
    """Prices table is built in code (never by the model), so no price can be invented.
    The model only adds a short buying tip grounded on the table."""
    product = state.get("product_query") or state["user_input"]
    offers = state.get("offers", []) or []

    if not offers:
        links = "\n".join(f"- {r['title']}: {r['url']}"
                          for r in (state.get("search_results") or [])[:5])
        text = (f"לא מצאתי מחירים אמינים עבור \"{product}\" בתוצאות החיפוש.\n"
                "אפשר לנסות לנסח את המוצר בצורה מדויקת יותר (סוג, מידה, דגם).")
        if links:
            text += f"\n\nתוצאות שעשויות לעזור:\n{links}"
        return {"final_answer": text}

    rows = ["| # | מוצר | חנות | מחיר | קישור |", "|---|---|---|---|---|"]
    for i, o in enumerate(offers, start=1):
        title = o["title"].replace("|", "-")[:60]
        rows.append(f"| {i} | {title} | {o['store']} | {_fmt_price(o['price'])} | "
                    f"{o['url']} |")
    table = "\n".join(rows)
    cheapest = offers[0]
    header = (f"מצאתי {len(offers)} הצעות עבור \"{product}\". הזולה ביותר: "
              f"{_fmt_price(cheapest['price'])} ב-{cheapest['store']}.")

    tip, update, err = _ask(
        state, "compose_prices", model=model, max_output_tokens=min(300, max_output_tokens),
        budget_tokens=budget_tokens, mock=mock, system=_system(skills_text),
        user=(f"המשתמש מחפש: {product}\nטבלת ההצעות:\n{table}\n\n"
              "כתוב 2–3 משפטים של טיפ קנייה (מה לבדוק לפני שקונים). אל תציין מחירים חדשים."),
        with_history=False)

    parts = [header, table]
    if tip and not err:
        parts.append(tip.strip())
    parts.append("המחירים נלקחו מתוצאות חיפוש ועשויים להשתנות. כדאי לוודא באתר החנות לפני רכישה.")
    update["final_answer"] = "\n\n".join(parts)
    return update
