"""Renovation agent: every route runs end-to-end in mock mode (no key, no network)."""

from core.agents.registry import get_agent
from core.runtime.orchestrator import run_agent


def _run(text):
    return run_agent(get_agent("renovation", mock=True), text)


def _nodes(final):
    return [e["node"] for e in final["trace"] if e["type"] == "node_end"]


def test_flooring_gets_notice_without_prices():
    final = _run("כמה עולה ריצוף פורצלן למטבח?")
    assert final["route"] == "excluded"
    assert "חנות פיזית" in final["final_answer"]
    assert "₪" not in final["final_answer"]


def test_bathtub_next_to_tiles_is_not_excluded():
    final = _run("כמה עולה אמבטיה שמתאימה בלי לשבור אריחים?")
    assert final["route"] == "price"


def test_out_of_scope_refused():
    final = _run("איך מכינים עוגת שוקולד?")
    assert final["route"] == "out_of_scope"
    assert "עוזר שיפוץ" in final["final_answer"]


def test_price_route_keeps_only_grounded_offers():
    final = _run("כמה עולה סוללה סמויה למקלחת?")
    assert final["route"] == "price"
    offers = final["offers"]
    assert [o["price"] for o in offers] == [990.0, 1290.0]  # sorted, the guide has no price
    assert "₪990" in final["final_answer"]
    assert {"search_prices", "extract_prices", "check_pages", "evaluate_prices",
            "compose_prices"} <= set(
        _nodes(final))


def test_evaluator_rejects_invented_price():
    from core.agents.renovation.nodes import evaluate_prices
    state = {"search_results": [{"title": "כיור", "url": "https://a.co.il/x",
                                 "snippet": "כיור במחיר 450 ש\"ח"}],
             "offers": [{"title": "כיור", "price": 450, "url": "https://a.co.il/x"},
                        {"title": "כיור", "price": 199, "url": "https://a.co.il/x"},
                        {"title": "כיור", "price": 300, "url": "https://made-up.co.il"}]}
    out = evaluate_prices(state)
    assert [o["price"] for o in out["offers"]] == [450.0]


def test_knowledge_route_falls_back_to_web_when_kb_has_no_answer():
    final = _run("איך מחדשים פרגולה מעץ?")
    assert final["route"] == "knowledge"
    assert "web_fallback" in _nodes(final)
    assert final["sources"]
