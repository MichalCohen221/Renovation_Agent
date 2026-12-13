"""Read a shop's product page: its price, delivery cost and text as they are right now.

Search results quote a page as it was when the search engine last saw it, so a price in them
can be out of date. This tool opens the page itself.

  * Every URL (and every redirect) is authorized by the PermissionBroker the caller passes.
    URLs come from search results, so addresses inside the local network are refused too.
  * robots.txt is respected, including its crawl delay. Shops are read in parallel, pages of
    one shop one after the other. The request says plainly that it is a program.
  * A shop that answers with a "prove you are a browser" page is not worked around: the page
    is reported as unreadable and the caller marks the price as not checked.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from core.security.permissions import PermissionBroker

_AGENT = "RenovationAssistant"
_HEADERS = {"User-Agent": f"{_AGENT}/1.0 (price check requested by a user)",
            "Accept-Language": "he,en;q=0.8"}
_MAX_BYTES = 4_000_000
_MAX_DELAY = 10.0
_MIN_TEXT = 500           # less text than this is a "loading" / block page, not a product


@dataclass
class ProductPage:
    title: str = ""
    text: str = ""                    # visible text, one block per line
    price: float | None = None        # the price the shop declares for this product
    delivery: float | None = None     # the delivery fee the shop declares, if it does


# ---------------------------------------------------------------------------- parsing

@dataclass
class _Found:
    ld: list[str] = field(default_factory=list)
    prices: list[str] = field(default_factory=list)
    currency: str = ""
    titles: dict[str, str] = field(default_factory=dict)


class _Parser(HTMLParser):
    _SKIP = {"script", "style", "noscript", "svg", "template"}
    _INLINE = {"span", "b", "strong", "i", "em", "a", "bdi", "font", "sup", "sub", "small",
               "u", "ins", "label", "img", "input"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found, self.out = _Found(), []
        self._skip, self._ld, self._title = "", False, ""

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        prop = a.get("itemprop") or a.get("property") or a.get("name") or ""
        if prop in ("price", "product:price:amount", "og:price:amount") and a.get("content"):
            self.found.prices.append(a["content"])
        elif prop in ("priceCurrency", "product:price:currency", "og:price:currency"):
            self.found.currency = a.get("content", "") or self.found.currency
        elif prop == "og:title":
            self.found.titles["og"] = a.get("content", "")
        if tag in self._SKIP and not self._skip:
            self._skip = tag
            self._ld = tag == "script" and "ld+json" in a.get("type", "")
            if self._ld:
                self.found.ld.append("")
        if tag in ("title", "h1") and tag not in self.found.titles:
            self._title = tag
        if tag not in self._INLINE:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag == self._skip:
            self._skip, self._ld = "", False
        if tag == self._title:
            self._title = ""
        self.out.append(" " if tag in self._INLINE else "\n")

    def handle_data(self, data):
        if self._ld:
            self.found.ld[-1] += data
        elif not self._skip:
            if self._title:
                t = self.found.titles
                t[self._title] = t.get(self._title, "") + data
            if self._title != "title":
                self.out.append(data)


def _number(value) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return None


def _walk(node):
    if isinstance(node, dict):
        yield node
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from _walk(child)


def _is_type(node: dict, name: str) -> bool:
    kind = node.get("@type")
    return name in (kind if isinstance(kind, list) else [kind])


def _declared(blocks: list[str]) -> tuple[float | None, float | None]:
    """(price, delivery) from schema.org data. None when the page declares several products."""
    prices, fees = set(), set()
    for raw in blocks:
        try:
            data = json.loads(raw, strict=False)
        except ValueError:
            continue
        for product in (n for n in _walk(data) if _is_type(n, "Product")):
            for offer in _walk(product.get("offers")):
                if offer.get("priceCurrency", "ILS") == "ILS" and (
                        _is_type(offer, "Offer") or _is_type(offer, "AggregateOffer")):
                    prices.add(_number(offer.get("price") or offer.get("lowPrice")))
                if isinstance(rate := offer.get("shippingRate"), dict) \
                        and rate.get("currency", "ILS") == "ILS":
                    fees.add(_number(rate.get("value")))
    prices -= {None, 0.0}
    fees.discard(None)
    return (prices.pop() if len(prices) == 1 else None,
            fees.pop() if len(fees) == 1 else None)


def parse_product_page(html: str) -> ProductPage | None:
    """None when this is not a readable page (a loading screen, a block page)."""
    p = _Parser()
    p.feed(html)
    lines = (re.sub(r"\s+", " ", x).strip() for x in "".join(p.out).split("\n"))
    text = "\n".join(x for x in lines if x)
    if len(text) < _MIN_TEXT:
        return None
    price, delivery = _declared(p.found.ld)
    if price is None and p.found.currency in ("", "ILS", "₪"):
        declared = {_number(x) for x in p.found.prices} - {None, 0.0}
        price = declared.pop() if len(declared) == 1 else None
    titles = p.found.titles
    title = next((t for k in ("h1", "og", "title") if (t := titles.get(k, "").strip())), "")
    return ProductPage(re.sub(r"\s+", " ", title), text, price, delivery)


# ---------------------------------------------------------------------------- network

def _authorize(url: str, broker: PermissionBroker) -> None:
    broker.authorize_url(url)
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or parts.port not in (None, 80, 443):
        raise ValueError(f"not a web page address: {url}")
    for info in socket.getaddrinfo(parts.hostname, None):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError(f"'{parts.hostname}' is not a public address")


def _get(client: httpx.Client, url: str, broker: PermissionBroker) -> str:
    for _ in range(4):
        _authorize(url, broker)
        with client.stream("GET", url) as resp:
            if resp.is_redirect:
                url = urljoin(url, resp.headers.get("location", ""))
                continue
            resp.raise_for_status()
            body = b""
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > _MAX_BYTES:
                    break
            return body.decode(resp.encoding or "utf-8", errors="replace")
    raise ValueError("too many redirects")


def _read_shop(urls: list[str], broker: PermissionBroker) -> dict[str, ProductPage | None]:
    out: dict[str, ProductPage | None] = dict.fromkeys(urls)
    with httpx.Client(timeout=10, headers=_HEADERS) as client:
        robots = RobotFileParser()
        try:
            robots.parse(_get(client, urljoin(urls[0], "/robots.txt"), broker).splitlines())
        except httpx.TransportError:
            return out                               # the shop does not answer at all
        except Exception:
            robots.parse([])                         # no robots.txt: nothing is disallowed
        robots.modified()                            # can_fetch refuses until this is set
        delay = min(float(robots.crawl_delay(_AGENT) or 1), _MAX_DELAY)
        for i, url in enumerate(urls):
            if not robots.can_fetch(_AGENT, url):
                continue
            if i:
                time.sleep(delay)
            try:
                out[url] = parse_product_page(_get(client, url, broker))
            except Exception:
                continue                             # unreadable: the price stays unchecked
    return out


def read_product_pages(urls: list[str], *, broker: PermissionBroker,
                       max_per_shop: int = 3) -> dict[str, ProductPage | None]:
    """{url: page}, with None for every page that could not be read."""
    shops: dict[str, list[str]] = {}
    for url in urls:
        shops.setdefault(urlparse(url).hostname or "", []).append(url)
    out: dict[str, ProductPage | None] = dict.fromkeys(urls)
    if shops:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for pages in pool.map(lambda u: _read_shop(u[:max_per_shop], broker),
                                  shops.values()):
                out.update(pages)
    return out
