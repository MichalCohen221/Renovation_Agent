"""Extensions used by the agent: Web-Search (DuckDuckGo) and RAG (BM25 knowledge base
with a 4-month refresh workflow)."""

from core.agents.renovation.knowledge import (  # noqa: F401
    build_index, expand_query, run_refresh, stale_docs,
)
from core.tools.web import SearchResult, web_search  # noqa: F401
