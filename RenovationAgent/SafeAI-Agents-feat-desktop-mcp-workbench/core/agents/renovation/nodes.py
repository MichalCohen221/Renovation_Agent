"""Node functions for the renovation agent.

Flow (see graph.py):
    guard_input -> classify -> one of four routes
      knowledge:    retrieve_knowledge -> (kb good enough? answer
                                           : web_fallback -> answer -> learn_knowledge)
      price:        search_prices -> check_pages -> extract_prices -> evaluate_prices
                      -> (no offer in the requested size & retries left? search_prices
                          : compose_prices)
      excluded:     excluded_notice   (flooring / wall cladding: fixed text, never prices)
      out_of_scope: refuse

Every node returns a partial state update. All model I/O goes through SafeAIProxy.
Model failures never crash the run: they become a clear Hebrew error in final_answer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from urllib.parse import urlparse

import httpx

from core.agents.renovation import learning
from core.agents.renovation import offers as offers_
from core.guardrails import policies
from core.guardrails.safeai_proxy import SafeAIProxy
from core.memory.short_term import build_messages
from core.providers.openrouter import BudgetExceeded, OpenRouterProvider
from core.runtime.state import AgentState
from core.security.api_keys import resolve_openrouter_key
from core.security.permissions import PermissionBroker
from core.tools.rag import LexicalIndex
from core.tools.web import SearchResult, web_search
from core.tools.web.openrouter_search import openrouter_search
from core.tools.web.product_page import read_product_pages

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

_PRICE_RE, _prices_in, _to_number = offers_.PRICE_RE, offers_.prices_in, offers_.to_number


def _contains_any(text: str, words: list[str]) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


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
        first = node not in by_node
        prev = dict(by_node.get(node) or {"model": model, "input_tokens": 0,
                                          "output_tokens": 0})
        prev["input_tokens"] += completion.input_tokens
        prev["output_tokens"] += completion.output_tokens
        billed, before = completion.cost_usd, 0.0 if first else prev.get("cost_usd")
        prev["cost_usd"] = None if billed is None or before is None else before + billed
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


def _search(state: AgentState, node: str, query: str, *, broker: PermissionBroker,
            max_results: int, backend: str, backend_cfg: dict,
            mock_results: list[SearchResult], mock: bool | None
            ) -> tuple[list[SearchResult], dict, str | None]:
    """Search with the backend from agent.yaml. Returns (results, state-update, error)."""
    if mock or (backend == "openrouter" and not resolve_openrouter_key()):
        return mock_results, {}, None
    if backend == "openrouter":
        try:
            results, completion = openrouter_search(query, broker=broker,
                                                    max_results=max_results, **backend_cfg)
        except Exception as exc:
            return [], {}, _http_error_text(exc)
        return results, _add_usage(state, node, backend_cfg["model"], completion), None
    return web_search(query, broker=broker, max_results=max_results,
                      recency=None, mock=False), {}, None


# The guardrail rejects model inputs over policies.MAX_INPUT_CHARS, and page text is long.
_MAX_CONTEXT_CHARS = 3200


def _fit(blocks: list[str], limit: int = _MAX_CONTEXT_CHARS) -> str:
    """Join blocks within `limit`, giving every block an equal share."""
    share = limit // max(1, len(blocks)) - 2
    return "\n\n".join(b if len(b) <= share else b[:share - 1] + "…" for b in blocks)


def _price_view(text: str, around: int = 70, max_prices: int = 4) -> str:
    """The parts of a page the extractor needs: the opening, and the text near each price."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= 320:
        return text
    spans = [(0, 100)]
    for m in list(_PRICE_RE.finditer(text))[:max_prices]:
        start, end = max(0, m.start() - around), min(len(text), m.end() + around // 2)
        if start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(end, spans[-1][1]))
        else:
            spans.append((start, end))
    return " … ".join(text[a:b] for a, b in spans)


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


def _parse_list(text: str) -> list | None:
    """The first JSON array in a model reply."""
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end < start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, list) else None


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
    "אם הסיווג knowledge והשאלה נשענת על השיחה הקודמת, כתוב ב-question את השאלה בניסוח מלא "
    "שמובן בלי השיחה. אחרת השאר אותו ריק.\n"
    'החזר JSON בלבד: {"route": "...", "product": "...", "question": "..."}'
)


def _strip_price_words(text: str, price_kws: list[str]) -> str:
    out = text
    for w in sorted(price_kws, key=len, reverse=True):
        out = out.replace(w, " ")
    out = re.sub(r"[?!.,:;]", " ", out)
    return re.sub(r"\s+", " ", out).strip()


def _first_index(text: str, words: list[str]) -> int:
    low = text.lower()
    return min((i for i in (low.find(w.lower()) for w in words) if i != -1), default=len(low))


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
    full_question = "" if state.get("history") else text
    provider_is_mock = _provider(model, 200, budget_tokens, mock).mock
    if not provider_is_mock:
        reply, update, err = _ask(state, "classify", model=model, max_output_tokens=200,
                                  budget_tokens=budget_tokens, mock=mock,
                                  system=_CLASSIFY_PROMPT, user=text)
        data = _parse_json(reply or "") if not err else None
        if isinstance(data, dict) and data.get("route") in {
                "price", "knowledge", "excluded", "out_of_scope"}:
            route, product = data["route"], (data.get("product") or "").strip()
            full_question = str(data.get("question") or "").strip() or text
    else:
        update = {}

    if route is None:
        # without the LLM: whichever is named first is the subject ("tiles for the bathtub"
        # is about tiles -> no prices; "a bathtub without breaking tiles" is about a bathtub)
        if mentions_excluded and (_first_index(text, excluded_kws)
                                  < _first_index(text, product_kws)):
            return {"route": "excluded", **update}
        route = _heuristic_route(text, price_kws, reno_kws)
    if route == "price" and not product:
        product = _strip_price_words(text, price_kws) or text

    # empty when a follow-up could not be resolved: "how do I install it?" alone is not a
    # question the knowledge base may remember
    out = {"route": route, "product_query": product, "full_question": full_question}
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
    question = state.get("full_question") or state["user_input"]
    chunks = learning.chunks_for(question)               # learned from this very question
    hits = index.search(expand_query(question), k=top_k) if index.N else []
    known = {c.text for c in chunks}
    # drop weak, off-topic chunks
    chunks += [c for c, s in hits if s >= min_score and c.text not in known]
    if not chunks:
        return {"kb_hit": False, "retrieved": "", "sources": []}
    blocks, sources = [], []
    for chunk in chunks[:top_k]:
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
                 suffix: str, mock: bool | None, backend: str = "duckduckgo",
                 backend_cfg: dict | None = None) -> dict:
    question = state.get("full_question") or state["user_input"]
    query = f"{question.strip()} {suffix}".strip()
    results, update, err = _search(state, "web_fallback", query, broker=broker,
                                   max_results=max_results, backend=backend,
                                   backend_cfg=backend_cfg or {},
                                   mock_results=_MOCK_KNOWLEDGE, mock=mock)
    blocks = [f"[{i}] {r.title[:100]} ({_domain(r.url)})\n{r.snippet}"
              for i, r in enumerate(results, start=1)]
    update.update({"retrieved": _fit(blocks), "sources": [r.url for r in results]})
    if err:
        update["error"] = err
    return update


def answer_knowledge(state: AgentState, *, model: str, max_output_tokens: int,
                     budget_tokens: int, mock: bool | None, skills_text: str) -> dict:
    ctx = state.get("retrieved", "")
    question = state["user_input"].strip()
    from_kb = bool(state.get("kb_hit"))
    if not ctx and state.get("error"):           # the search itself failed: say why
        return {"final_answer": f"⚠️ {state['error']}"}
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


def learn_knowledge(state: AgentState, *, model: str, budget_tokens: int, mock: bool | None,
                    index: LexicalIndex, on_saved: Callable[[], None]) -> dict:
    """Keep the lasting part of a web answer in the knowledge base. The answer is already
    written at this point, so a failure here only means that nothing is saved."""
    from core.agents.renovation.knowledge import expand_query
    question = state.get("full_question", "")
    if not question or not learning.is_lasting(question) or _provider(
            model, 900, budget_tokens, mock).mock:
        return {}                                        # never save a canned demo answer
    near = [c.text for c, _ in index.search(expand_query(question), k=2)] if index.N else []
    user = f"שאלה: {question[:400]}\n\n" + _fit([
        f"התשובה שניתנה:\n{state.get('final_answer', '')}",
        f"מידע מהרשת:\n{state.get('retrieved', '')}",
        "כבר קיים במאגר:\n" + ("\n".join(near) or "(אין)")])
    reply, update, err = _ask(state, "learn_knowledge", model=model, max_output_tokens=900,
                              budget_tokens=budget_tokens, mock=mock, system=learning.PROMPT,
                              user=user, with_history=False)
    sources = [s for s in state.get("sources", []) or [] if s.startswith("http")]
    found = None if err else learning.parse_reply(reply, sources)
    if found:
        try:
            if saved := learning.save(question, *found, sources):
                update["learned"] = saved
                on_saved()
        except OSError as exc:
            update["learn_error"] = str(exc)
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
                  suffix: str, mock: bool | None, backend: str = "duckduckgo",
                  backend_cfg: dict | None = None) -> dict:
    attempt = int(state.get("price_attempts", 0)) + 1
    product = state.get("product_query") or state["user_input"]
    # the retry (sent back by the evaluator gate) widens the query
    query = f"{product} {suffix}" if attempt == 1 else f"{product} מחיר בישראל קנייה אונליין"
    if attempt > 1 and state.get("offers"):      # products were found, but not in this size
        size = offers_.size_of(product) or offers_.size_of(state["user_input"])
        query = f"{product} מידה {' על '.join(f'{s:g}' for s in size)} ס\"מ {suffix}"
    results, update, err = _search(state, "search_prices", query, broker=broker,
                                   max_results=max_results, backend=backend,
                                   backend_cfg=backend_cfg or {},
                                   mock_results=_mock_price_results(product), mock=mock)
    # keep results from earlier attempts too
    seen = {r["url"] for r in state.get("search_results", []) or []}
    merged = list(state.get("search_results", []) or [])
    for r in results:
        if r.url not in seen:
            merged.append({"title": r.title, "url": r.url, "snippet": r.snippet})
            seen.add(r.url)
    update.update({"price_attempts": attempt, "search_results": merged,
                   "search_from": len(state.get("search_results", []) or []),
                   "sources": [r["url"] for r in merged]})
    if err:
        update["error"] = err
    return update


def _page_facts(title: str, text: str, price: float | None, delivery: float | None,
                checked: bool) -> dict:
    """What later steps need from a page (or, if it could not be read, from the snippet)."""
    return {"checked": checked, "title": title, "price": price, "delivery": delivery,
            "amounts": sorted(set(_prices_in(text)) | ({price} if price else set())),
            "sizes": [list(s) for s in offers_.sizes_in(text)][:30],
            "price_view": _price_view(text), "size_view": offers_.size_lines(text),
            "delivery_view": offers_.delivery_lines(text)}


def check_pages(state: AgentState, *, enabled: bool, max_per_shop: int,
                mock: bool | None) -> dict:
    """Open every result found in this round and read the current price and delivery there.

    The pages belong to shops nobody can list in advance, so this step gets a broker of its
    own that allows exactly the hosts the search returned, and nothing else.
    """
    results = _new_results(state)
    pages: dict = {}
    if enabled and not mock and results:
        hosts = {urlparse(r["url"]).hostname or "" for r in results} - {""}
        hosts |= {h[4:] if h.startswith("www.") else f"www.{h}" for h in hosts}
        if hosts:                                  # an empty allowlist would allow everything
            pages = read_product_pages([r["url"] for r in results], max_per_shop=max_per_shop,
                                       broker=PermissionBroker(domain_allowlist=sorted(hosts),
                                                               allow_network=True))
    facts = dict(state.get("pages", {}) or {})
    for r in results:
        page = pages.get(r["url"])
        facts[r["url"]] = (
            _page_facts(page.title or r["title"], f"{page.title}\n{page.text}", page.price,
                        page.delivery, True) if page else
            _page_facts(r["title"], f"{r['title']}\n{r['snippet']}", None, None, False))
    return {"pages": facts}


def _new_results(state: AgentState) -> list[dict]:
    """The results of the latest search round (a retry keeps the earlier ones too)."""
    return (state.get("search_results", []) or [])[int(state.get("search_from", 0)):]


_EXTRACT_PROMPT = (
    "לפניך תוצאות מאתרי חנויות. חלץ מהן הצעות מחיר למוצר המבוקש.\n"
    "כללים: כלול כל מוצר מהסוג המבוקש, גם אם המידה שלו שונה מהמבוקש. אל תכלול מוצרים מסוג "
    "אחר, אביזרים נלווים, מדריכים או דפי קטגוריה. רק מספרים שמופיעים במפורש באותה תוצאה. "
    "לא להמציא.\n"
    "price: מחיר המוצר עצמו בשקלים: לא דמי משלוח, לא תוספות, לא תשלום חודשי, לא מחיר קודם "
    "לפני הנחה. אם כתוב 'מחיר בדף', זה המחיר.\n"
    "size: מידת המוצר בס\"מ כפי שכתובה, למשל 70x150, או null.\n"
    "delivery: עלות משלוח או הובלה לבית עבור סוג המוצר הזה. 0 רק אם כתוב שהמשלוח חינם למוצר "
    "כזה. לא איסוף עצמי, לא התקנה, ולא מחיר שנוגע לסוג מוצר אחר (למשל אביזרים קטנים). אם לא "
    "ברור, null.\n"
    "title קצר, עד 8 מילים. n הוא מספר התוצאה. החזר JSON בלבד: "
    '[{"n": 1, "title": "...", "store": "...", "price": 0, "size": null, "delivery": null}]. '
    "אם אין הצעות, החזר []."
)

_EXTRACT_BATCH = 4            # results per model call, so each page gets enough room


def _regex_offers(results: list[dict], pages: dict) -> list[dict]:
    """Without the model: the price the shop declares, or the only price on the page, so a
    delivery fee or another product is never mistaken for the product's price."""
    offers = []
    for r in results:
        page = pages[r["url"]]
        price = page["price"] or (page["amounts"][0] if len(page["amounts"]) == 1 else None)
        if price:
            offers.append({"title": r["title"], "store": _domain(r["url"]),
                           "price": price, "url": r["url"]})
    return offers


def _offer_view(i: int, r: dict, page: dict) -> str:
    """One result as the extractor sees it, the decisive facts first."""
    parts = [f"[{i}] {page['title'][:90]} ({_domain(r['url'])})"]
    if page["price"]:
        parts.append(f"מחיר בדף: {page['price']:g}")
    if page["delivery"] is not None:
        parts.append(f"דמי משלוח בדף: {page['delivery']:g}")
    elif page["delivery_view"]:
        parts.append("משלוח: " + " | ".join(page["delivery_view"]))
    if len(offers_.size_of(page["title"])) < 2 and page["size_view"]:
        parts.append("מידות: " + " | ".join(page["size_view"]))
    if not page["price"]:
        parts.append(page["price_view"])
    return "\n".join(parts)


def extract_prices(state: AgentState, *, model: str, budget_tokens: int,
                   mock: bool | None) -> dict:
    results, pages = _new_results(state), state.get("pages", {}) or {}
    offers = list(state.get("offers", []) or [])        # kept from an earlier search round
    if not results:
        return {"offers": offers}
    if _provider(model, 700, budget_tokens, mock).mock:
        return {"offers": offers + _regex_offers(results, pages)}

    update: dict = {}
    for start in range(0, len(results), _EXTRACT_BATCH):
        batch = results[start:start + _EXTRACT_BATCH]
        # results are numbered and the url is attached here, so the model can't alter a link
        listing = _fit([_offer_view(i, r, pages[r["url"]]) for i, r in enumerate(batch, start=1)])
        user = f"המוצר המבוקש: {state.get('product_query', '')}\n\nתוצאות:\n{listing}"
        reply, spent, err = _ask({**state, **update}, "extract_prices", model=model,
                                 max_output_tokens=700, budget_tokens=budget_tokens, mock=mock,
                                 system=_EXTRACT_PROMPT, user=user, with_history=False)
        update.update(spent)
        data = _parse_list(reply or "") if not err else None
        if data is None:
            offers += _regex_offers(batch, pages)
            continue
        for o in data:
            n = o.get("n") if isinstance(o, dict) else None
            if isinstance(n, int) and 1 <= n <= len(batch):
                offers.append({**o, "url": batch[n - 1]["url"]})
    update["offers"] = offers
    return update


def _offer_size(offer: dict, page: dict) -> tuple[float, ...]:
    """The size in the page's title; else the one the model read, if the page states it."""
    size = offers_.size_of(page["title"])
    if len(size) < 2:
        said = offers_.size_of(str(offer.get("size") or ""))
        stated = {tuple(s) for s in page["sizes"]}
        digits = " ".join(page["size_view"] + [page["title"]])
        if len(said) == 2 and (said in stated or all(
                re.search(rf"(?<!\d){s:g}(?!\d)", digits) for s in said)):
            return said
    return size


def evaluate_prices(state: AgentState) -> dict:
    """Evaluator: keep only offers grounded in the shop's page, and rank them.

    * The URL must be one of the results.
    * The page was read: the price the shop declares wins over anything the model or the
      search snippet said; with no declared price, the price must appear in the page text.
    * The page could not be read: the price must appear in the snippet, and the offer is
      marked checked=False so the user sees that nobody confirmed it.
    * A delivery fee is kept only with the line that states it.
    Order: requested size first, then checked prices, then the amount the user asked about.
    """
    asked = state.get("user_input", "")
    wanted = offers_.size_of(state.get("product_query", "")) or offers_.size_of(asked)
    by_total = offers_.wants_delivery(asked)
    results = {r["url"]: r for r in state.get("search_results", []) or []}
    pages = state.get("pages", {}) or {}
    kept, rejected, seen = [], 0, set()
    for o in state.get("offers", []) or []:
        url = o.get("url", "") if isinstance(o, dict) else ""
        src = results.get(url)
        if not src or url in seen:
            rejected += 1
            continue
        page = pages.get(url) or _page_facts(
            src["title"], f"{src['title']}\n{src['snippet']}", None, None, False)
        price = page["price"] or _to_number(o.get("price"))
        if price is None or price < 5 or not any(abs(price - p) < 0.01 for p in page["amounts"]):
            rejected += 1
            continue
        seen.add(url)

        fee, note = page["delivery"], ""
        if fee is None and (said := _to_number(o.get("delivery"))) is not None:
            note = offers_.supports_delivery(said, page["delivery_view"])
            fee = said if note else None
        size = _offer_size(o, page)
        kept.append({"title": (o.get("title") or src["title"]).strip(),
                     "store": (o.get("store") or _domain(url)).strip(),
                     "price": price, "url": url, "checked": page["checked"],
                     "size": offers_.format_size(size),
                     "size_match": offers_.size_match(wanted, size),
                     "delivery": fee, "delivery_note": note,
                     "total": None if fee is None else price + fee})

    def rank(o: dict) -> tuple:
        return (o["size_match"] in ("different", "unknown"),
                not o["checked"], by_total and o["total"] is None,
                o["total"] if by_total and o["total"] is not None else o["price"])

    kept.sort(key=rank)
    unchecked = sum(not o["checked"] for o in kept)
    return {"offers": kept,
            "eval_notes": f"נשמרו {len(kept)} הצעות ({unchecked} לא נבדקו בדף החנות), "
                          f"נפסלו {rejected} (לא מבוססות על המקור)."}


def _fmt_price(p: float) -> str:
    return f"₪{p:,.0f}" if float(p).is_integer() else f"₪{p:,.2f}"


def _fmt_delivery(o: dict) -> str:
    if o["delivery"] is None:
        return "לא ידוע"
    return _fmt_price(o["delivery"]) if o["delivery"] else "חינם"


def _price_header(product: str, asked: str, offers: list[dict]) -> str:
    """The bottom line: size first, then the best offer, what it includes, and the budget.
    Written in code so that it always agrees with the table."""
    best = offers[0]
    wanted = offers_.format_size(offers_.size_of(product) or offers_.size_of(asked))
    by_total = offers_.wants_delivery(asked)
    out = [f"מצאתי {len(offers)} הצעות עבור \"{product}\"." if len(offers) > 1
           else f"מצאתי הצעה אחת עבור \"{product}\"."]
    exact = [o for o in offers if o["size_match"] == "exact"]
    if wanted and not exact:
        out.append(f"אף אחת מהן לא במידה {wanted} ס\"מ שביקשת, כך שכדאי לבדוק אם מידה אחרת "
                   "מתאימה לך.")
    elif wanted and len(exact) < len(offers):
        out.append(f"{len(exact)} מהן במידה {wanted} ס\"מ שביקשת, והן מופיעות ראשונות.")

    amount = best["price"]
    if by_total and best["total"] is not None:
        amount = best["total"]
        fee = (f"{_fmt_price(best['price'])} ועוד {_fmt_price(best['delivery'])} הובלה"
               if best["delivery"] else "הובלה חינם")
        known = "מבין אלה שמחיר ההובלה שלהן ידוע, " if any(
            o["total"] is None for o in offers) else ""
        line = f"{known}הזולה ביותר כולל הובלה: {_fmt_price(amount)} ב-{best['store']} ({fee})."
    elif by_total:
        line = (f"הזולה ביותר: {_fmt_price(amount)} ב-{best['store']}, לפני הובלה. לא מצאתי "
                "כמה עולה ההובלה, וצריך לברר זאת מול החנות.")
    else:
        line = f"הזולה ביותר: {_fmt_price(amount)} ב-{best['store']}"
        line += (f", ועוד {_fmt_price(best['delivery'])} הובלה." if best["delivery"] else ".")
    if best["size_match"] in ("exact", "") or not wanted:
        out.append(line)
    else:
        out.append(line[:-1] + f", במידה {best['size'] or 'שלא צוינה'}.")
    if not best["checked"]:
        out.append("את המחיר הזה לא הצלחתי לאמת בדף החנות.")

    budget = offers_.budget_in(asked)
    if budget and amount > budget:
        out.append(f"זה {_fmt_price(amount - budget)} יותר מ-{_fmt_price(budget)} שכתבת.")
    # an offer with no known delivery fee may still turn out cheaper: say so
    open_ = [o for o in offers if o["total"] is None and o["price"] < amount
             and (o["size_match"] == best["size_match"])]
    if by_total and open_ and best["total"] is not None:
        low = min(open_, key=lambda o: o["price"])
        out.append(f"שים לב: ב-{low['store']} המחיר הוא {_fmt_price(low['price'])} לפני הובלה, "
                   "אבל לא מצאתי כמה עולה ההובלה שם. כדאי לברר.")
    return " ".join(out)


def compose_prices(state: AgentState, *, model: str, max_output_tokens: int,
                   budget_tokens: int, mock: bool | None, skills_text: str) -> dict:
    """Prices table is built in code (never by the model), so no price can be invented.
    The model only adds a short buying tip grounded on the table."""
    product = state.get("product_query") or state["user_input"]
    offers = state.get("offers", []) or []

    if not offers and state.get("error"):        # the search itself failed: say why
        return {"final_answer": f"⚠️ {state['error']}"}
    if not offers:
        links = "\n".join(f"- {r['title']}: {r['url']}"
                          for r in (state.get("search_results") or [])[:5])
        text = (f"לא מצאתי מחירים אמינים עבור \"{product}\" בתוצאות החיפוש.\n"
                "אפשר לנסות לנסח את המוצר בצורה מדויקת יותר (סוג, מידה, דגם).")
        if links:
            text += f"\n\nתוצאות שעשויות לעזור:\n{links}"
        return {"final_answer": text}

    rows = ["| # | מוצר | מידה (ס\"מ) | חנות | מחיר | הובלה | סה\"כ | בדיקת מחיר | קישור |",
            "|---|---|---|---|---|---|---|---|---|"]
    for i, o in enumerate(offers, start=1):
        title = o["title"].replace("|", "-")[:60]
        size = (o["size"] or "לא צוינה") + (" (לא המידה שביקשת)"
                                            if o["size_match"] == "different" else "")
        total = "לא ידוע" if o["total"] is None else _fmt_price(o["total"])
        rows.append(f"| {i} | {title} | {size} | {o['store']} | {_fmt_price(o['price'])} | "
                    f"{_fmt_delivery(o)} | {total} | "
                    f"{'נבדק בדף החנות' if o['checked'] else 'מתוצאת חיפוש, לא נבדק'} | "
                    f"{o['url']} |")
    table = "\n".join(rows)
    brief = "\n".join(f"- {o['title'][:60]}, {o['size'] or 'מידה לא צוינה'}, {o['store']}"
                      for o in offers)                  # no urls: long and useless here
    header = _price_header(product, state["user_input"], offers)

    tip, update, err = _ask(
        state, "compose_prices", model=model, max_output_tokens=min(300, max_output_tokens),
        budget_tokens=budget_tokens, mock=mock, system=_system(skills_text),
        user=(f"המשתמש מחפש: {product}\nההצעות:\n{brief}\n\n"
              "כתוב טיפ קנייה של 2–3 משפטים קצרים בפסקה אחת (מה לבדוק לפני שקונים). בלי כותרות, "
              "בלי רשימות ובלי מחירים."),
        with_history=False)

    parts = [header, table]
    if tip and not err:
        parts.append(tip.strip())
    if any(not o["checked"] for o in offers):
        parts.append("בשורות שמסומנות \"לא נבדק\" לא הצלחתי לפתוח את דף החנות. המחיר שם הוא "
                     "מתוצאת החיפוש, וייתכן שהוא כבר השתנה.")
    parts.append("דמי ההובלה הם לפי מה שכתוב בדף המוצר, ועשויים להשתנות לפי אזור וקומה.")
    update["final_answer"] = "\n\n".join(parts)
    return update
