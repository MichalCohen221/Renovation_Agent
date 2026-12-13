"""Web search tools, both returning SearchResult items.

search.py             DuckDuckGo over httpx (no key).
openrouter_search.py  OpenRouter's built-in web search (uses the OpenRouter key). Import it
                      from its module: it depends on the provider and guardrails layers.
"""

from core.tools.web.search import SearchResult, web_search

__all__ = ["SearchResult", "web_search"]
