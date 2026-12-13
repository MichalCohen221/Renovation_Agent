"""Web search through OpenRouter — for networks where DuckDuckGo is filtered.

Uses OpenRouter's `openrouter:web_search` server tool (it replaces the deprecated `web`
plugin and the ":online" model suffix; docs: openrouter.ai/docs → Web Search). OpenRouter
runs the search on its side, so the only host this computer contacts is openrouter.ai.

Results come back as `url_citation` annotations: {url, title, content}, where `content` is
text quoted from the page. That is mapped to the same SearchResult the DuckDuckGo tool
returns, so price extraction and the evaluator work on either backend. The small model that
carries the request only triggers the search: its own wording is never used.

Unlike the DuckDuckGo tool this one raises on failure (no credit, bad key, rate limit), so
the agent can tell the user what is wrong instead of "nothing found".
"""

from __future__ import annotations

from core.guardrails.safeai_proxy import SafeAIProxy
from core.providers.openrouter import OPENROUTER_URL, Completion, OpenRouterProvider
from core.security.permissions import PermissionBroker
from core.tools.web.search import SearchResult

_SYSTEM = ("Run exactly one web search with the user's text as the query, unchanged. "
           "Then reply with the single word: done")


def openrouter_search(query: str, *, broker: PermissionBroker, model: str,
                      max_results: int = 8, engine: str = "exa",
                      max_characters: int = 1500) -> tuple[list[SearchResult], Completion]:
    """Return (results, completion). The completion carries token usage and cost."""
    broker.authorize_url(OPENROUTER_URL)
    provider = OpenRouterProvider(model=model, max_output_tokens=200, mock=False, extra_body={
        "tools": [{"type": "openrouter:web_search", "parameters": {
            "engine": engine, "max_results": max_results, "max_total_results": max_results,
            "max_characters": max_characters}}],
    })
    res = SafeAIProxy(provider).complete([
        {"role": "system", "content": _SYSTEM}, {"role": "user", "content": query}])
    if res.completion is None:
        raise RuntimeError(f"החיפוש נחסם על ידי שכבת ההגנה ({res.reason})")

    results, seen = [], set()
    for a in res.completion.annotations:
        c = a.get("url_citation") or {}
        url = c.get("url") or ""
        if a.get("type") == "url_citation" and url and url not in seen:
            seen.add(url)
            results.append(SearchResult(title=(c.get("title") or url).strip(), url=url,
                                        snippet=(c.get("content") or "").strip()))
    return results[:max_results], res.completion
