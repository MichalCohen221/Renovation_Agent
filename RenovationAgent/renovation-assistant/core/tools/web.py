"""Web search through DuckDuckGo's HTML endpoint (no key needed)."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from core.security.permissions import PermissionBroker

_ENDPOINT = "https://html.duckduckgo.com/html/"
_RESULT = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>(?P<title>.*?)</a>'
    r'(?P<rest>.*?)(?=<a[^>]+class="result__a"|$)', re.DOTALL)
_SNIPPET = re.compile(r'class="result__snippet"[^>]*>(?P<s>.*?)</a>', re.DOTALL)
_TAG = re.compile(r"<[^>]+>")


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str


def _clean(raw: str) -> str:
    return " ".join(html.unescape(_TAG.sub("", raw)).split())


def _real_url(href: str) -> str:
    href = html.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    q = parse_qs(urlparse(href).query)
    return unquote(q["uddg"][0]) if "uddg" in q else href


def web_search(query: str, *, broker: PermissionBroker | None = None, max_results: int = 8,
               recency: str | None = None, mock: bool | None = False) -> list[SearchResult]:
    if mock:
        return [SearchResult(title=f"[MOCK] {query}", url="https://example.com/mock",
                             snippet="תוצאת הדגמה.")]
    if broker:
        broker.check_url(_ENDPOINT)
    data = {"q": query, "kl": "il-he"}
    if recency:
        data["df"] = recency
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) RenovationAssistant"}
    with httpx.Client(timeout=20, follow_redirects=True) as client:
        r = client.post(_ENDPOINT, data=data, headers=headers)
        r.raise_for_status()
    out = []
    for m in _RESULT.finditer(r.text):
        url = _real_url(m.group("href"))
        if "duckduckgo.com/y.js" in url:       # ads
            continue
        sn = _SNIPPET.search(m.group("rest"))
        out.append(SearchResult(title=_clean(m.group("title")), url=url,
                                snippet=_clean(sn.group("s")) if sn else ""))
        if len(out) >= max_results:
            break
    return out
