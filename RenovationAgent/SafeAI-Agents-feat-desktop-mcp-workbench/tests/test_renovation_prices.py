"""Prices are read on the shop's page: current price, delivery, size, and honest markers."""

import httpx
import pytest

from core.agents.renovation import graph, nodes, offers
from core.security.permissions import PermissionBroker, PermissionError_
from core.tools.web import product_page

FILLER = "<p>" + "תיאור המוצר ופרטים נוספים. " * 40 + "</p>"
PAGE = f"""<html><head><title>חנות</title></head><body><h1>אמבטיה 70 ס"מ על 150 ס"מ MTI-91</h1>
<span itemprop="price" content="869.00">869.00</span><meta itemprop="priceCurrency" content="ILS">
<p>* הובלה עד המדרכה לבית הלקוח 200₪ (אזורים מרוחקים תתכן תוספת)</p>
<p>משלוח חינם – אביזרים קטנים (בקנייה מעל 299 ₪)</p><script>var x = "₪1";</script>{FILLER}</body></html>"""
URL = "https://shop.co.il/a"
ASK = "אמבטיה אקרילית 50*150 בסביבות 850 שח כולל משלוח"


def _state(**kw):
    return {"user_input": ASK, "product_query": "אמבטיה אקרילית 50x150", "search_results": [
        {"title": "אמבטיה 70x150", "url": URL, "snippet": "מחיר ₪850"}], **kw}


def _check(monkeypatch, page):
    monkeypatch.setattr(nodes, "read_product_pages",
                        lambda urls, **kw: {u: page for u in urls})
    return nodes.check_pages(_state(), enabled=True, max_per_shop=3, mock=False)["pages"]


def test_page_price_replaces_stale_snippet_price(monkeypatch):
    pages = _check(monkeypatch, product_page.parse_product_page(PAGE))
    offer = nodes.evaluate_prices(_state(pages=pages, offers=[
        {"title": "אמבטיה", "price": 850, "delivery": 200, "url": URL}]))["offers"][0]
    assert (offer["price"], offer["delivery"], offer["total"]) == (869, 200, 1069)
    assert offer["checked"] and "200₪" in offer["delivery_note"]
    assert (offer["size"], offer["size_match"]) == ("70×150", "different")
    header = nodes._price_header("אמבטיה 50x150", ASK, [offer])
    assert "₪1,069" in header and "₪219 יותר" in header and "לא במידה 50×150" in header


def test_unreadable_page_is_marked_and_delivery_stays_unknown(monkeypatch):
    pages = _check(monkeypatch, None)
    offer = nodes.evaluate_prices(_state(pages=pages, offers=[
        {"title": "אמבטיה", "price": 850, "delivery": 120, "url": URL}]))["offers"][0]
    assert offer["checked"] is False
    assert offer["delivery"] is None and offer["total"] is None      # 120 is stated nowhere
    assert "לא מצאתי כמה עולה ההובלה" in nodes._price_header("אמבטיה", ASK, [offer])


def test_exact_size_first_then_total():
    def page(title, price, fee):
        return nodes._page_facts(title, title, price, fee, True)
    data = {"https://a.co.il": page("אמבטיה 70x150", 500, 0),
            "https://b.co.il": page("אמבטיה 150x50", 900, 50),
            "https://c.co.il": page("אמבטיה 50x150", 800, 300)}
    state = _state(pages=data, offers=[{"url": u} for u in data], search_results=[
        {"title": "", "url": u, "snippet": ""} for u in data])
    assert [o["url"][8] for o in nodes.evaluate_prices(state)["offers"]] == ["b", "c", "a"]


def test_searches_again_when_no_offer_has_the_size():
    other = {"offers": [{"size_match": "different"}], "price_attempts": 1}
    assert graph._after_evaluate(other) == "search_prices"
    assert graph._after_evaluate({**other, "price_attempts": 2}) == "compose_prices"
    assert graph._after_evaluate({**other, "offers": [{"size_match": ""}]}) == "compose_prices"


def test_declared_product_price_and_shipping():
    ld = ('{"@type":"Product","offers":{"@type":"Offer","price":"900","priceCurrency":"ILS",'
          '"shippingDetails":{"shippingRate":{"value":"150","currency":"ILS"}}}}')
    page = product_page.parse_product_page(
        f'<h1>x</h1><script type="application/ld+json">{ld}</script>{FILLER}')
    assert (page.price, page.delivery) == (900, 150)
    assert product_page.parse_product_page("<h1>טוען את העמוד...</h1>") is None


@pytest.mark.parametrize("text,size", [
    ("50*150", (50, 150)), ("70סמ על 150 סמ", (70, 150)), ("1.20x2.60", (120, 260)),
    ("ארון 80 ס\"מ", (80,)), ("לוח 12.5 מ\"מ", ()), ("דגם MTI-91", ())])
def test_sizes(text, size):
    assert offers.size_of(text) == size


def test_page_reader_stays_inside_the_allowlist(monkeypatch):
    sent = []

    def handler(request):
        sent.append(request.url.host)
        if request.url.path == "/a":
            return httpx.Response(302, headers={"location": "https://elsewhere.com/"})
        return httpx.Response(404)

    real = httpx.Client
    monkeypatch.setattr(product_page.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(product_page.socket, "getaddrinfo",
                        lambda *a: [(0, 0, 0, "", ("8.8.8.8", 0))])
    broker = PermissionBroker(domain_allowlist=["shop.co.il"], allow_network=True)
    assert product_page.read_product_pages([URL], broker=broker) == {URL: None}
    assert set(sent) == {"shop.co.il"}

    with pytest.raises(PermissionError_):
        product_page._authorize("https://elsewhere.com/", broker)
    monkeypatch.setattr(product_page.socket, "getaddrinfo",
                        lambda *a: [(0, 0, 0, "", ("192.168.1.1", 0))])
    with pytest.raises(ValueError):
        product_page._authorize(URL, broker)
