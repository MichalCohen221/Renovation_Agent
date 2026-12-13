"""The renovation screen's backend: local login, its endpoints, and the OpenRouter search."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from core.agents.renovation import nodes
from core.providers import openrouter
from core.security.permissions import PermissionBroker


@pytest.fixture
def client(monkeypatch, tmp_path):
    from core.server.app import app
    monkeypatch.setenv("MONGODB_URI", "mongodb+srv://<user>:<password>@x")   # the template
    monkeypatch.setenv("AI_AGENTS_HOME", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr("core.security.api_keys.get_stored_key", lambda: None)
    return TestClient(app)


@pytest.fixture
def auth(client):
    body = {"email": "a@example.com", "password": "secret1"}
    return {"Authorization": "Bearer " + client.post("/auth/register", json=body)
            .json()["access_token"]}


def test_local_login_without_mongodb(client, auth, tmp_path):
    good = {"email": "a@example.com", "password": "secret1"}
    assert client.post("/auth/login", json=good).status_code == 200
    assert client.post("/auth/login", json={**good, "password": "wrong1"}).status_code == 401
    assert client.post("/auth/register", json=good).status_code == 409
    assert "secret1" not in (tmp_path / "users.json").read_text(encoding="utf-8")


def test_endpoints_need_login(client):
    assert client.get("/renovation/info").status_code in (401, 403)


def test_info_lists_products_and_notice(client, auth):
    info = client.get("/renovation/info", headers=auth).json()
    assert info["demo"] is True
    assert len(info["categories"]) >= 9
    assert "חנות פיזית" in info["excluded_notice"]


def test_ws_run_accepts_history(client, auth):
    token = auth["Authorization"].split()[1]
    with client.websocket_connect(f"/ws/run?token={token}") as ws:
        ws.send_json({"agent": "renovation", "question": "כמה עולה כיור?",
                      "history": [{"role": "user", "content": "שלום"},
                                  {"role": "system", "content": "ignored"}]})
        msg = ws.receive_json()
        while msg["kind"] == "event":
            msg = ws.receive_json()
    assert msg["kind"] == "result"
    assert msg["data"]["offers"]
    assert [h["role"] for h in msg["data"]["history"]] == ["user"]


def test_knowledge_refresh_writes_only_after_approval(client, auth, monkeypatch, tmp_path):
    from core.agents.renovation import knowledge
    doc = tmp_path / "trends.md"
    doc.write_text("---\ntitle: מגמות\nvolatility: volatile\nupdated: 2020-01-01\n---\n\nישן\n",
                   encoding="utf-8")
    monkeypatch.setattr(knowledge, "CORPUS_DIR", tmp_path)
    monkeypatch.setattr(knowledge, "_draft_updates", lambda s, **kw: {"skipped": [], "drafts": [
        {"path": str(doc), "title": "מגמות", "content": "---\ntitle: מגמות\n---\n\nחדש\n",
         "sources": []}]})

    def draft():
        return client.post("/renovation/knowledge/draft", json={"force": True},
                           headers=auth).json()

    def decide(run_id, approve):
        return client.post("/renovation/knowledge/decide", headers=auth,
                           json={"run_id": run_id, "approve": approve})

    first = draft()
    assert first["drafts"][0]["content"] == "חדש"
    assert decide(first["run_id"], False).json() == {"written": []}
    assert "ישן" in doc.read_text(encoding="utf-8")
    assert decide(first["run_id"], True).status_code == 404      # a decision is used once

    assert decide(draft()["run_id"], True).json() == {"written": ["מגמות"]}
    assert "חדש" in doc.read_text(encoding="utf-8")


def test_tiles_for_a_product_stay_excluded_without_the_model():
    from core.agents.registry import get_agent
    from core.runtime.orchestrator import run_agent
    final = run_agent(get_agent("renovation", mock=True), "כמה עולים אריחים לאמבטיה?")
    assert final["route"] == "excluded"
    assert "₪" not in final["final_answer"]


# --- OpenRouter web search ------------------------------------------------------------

def _openrouter(monkeypatch, handler):
    """Route the provider's httpx client to `handler`."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.setattr("core.security.api_keys.get_stored_key", lambda: None)
    real = httpx.Client
    monkeypatch.setattr(openrouter.httpx, "Client",
                        lambda **kw: real(transport=httpx.MockTransport(handler)))


CFG = {"model": "m", "engine": "exa", "max_characters": 1500}


def _search(broker):
    return nodes.search_prices({"user_input": "כיור", "product_query": "כיור"}, broker=broker,
                               max_results=8, suffix="מחיר", mock=None, backend="openrouter",
                               backend_cfg=CFG)


def test_search_results_come_from_citations(monkeypatch):
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        cite = {"type": "url_citation", "url_citation": {
            "url": "https://shop.co.il/a", "title": "כיור", "content": "כיור\nPrice: 450 ILS."}}
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "done", "annotations": [cite, cite]}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "cost": 0.007}})

    _openrouter(monkeypatch, handler)
    out = _search(PermissionBroker(domain_allowlist=["openrouter.ai"], allow_network=True))
    assert sent["tools"][0]["type"] == "openrouter:web_search"
    assert out["search_results"] == [
        {"title": "כיור", "url": "https://shop.co.il/a", "snippet": "כיור\nPrice: 450 ILS."}]
    assert out["usage_by_node"]["search_prices"]["cost_usd"] == 0.007

    # the evaluator still checks every price against the cited page text
    kept = nodes.evaluate_prices({**out, "offers": [
        {"price": 450, "url": "https://shop.co.il/a"}, {"price": 99, "url": "https://shop.co.il/a"}]})
    assert [o["price"] for o in kept["offers"]] == [450.0]


def test_search_is_gated_by_the_broker(monkeypatch):
    _openrouter(monkeypatch, lambda r: pytest.fail("network call without permission"))
    out = _search(PermissionBroker(domain_allowlist=["example.com"], allow_network=True))
    assert out["error"] and not out["search_results"]


def test_search_failure_is_explained(monkeypatch):
    _openrouter(monkeypatch, lambda r: httpx.Response(402, json={}))
    out = _search(PermissionBroker(domain_allowlist=["openrouter.ai"], allow_network=True))
    assert "קרדיט" in out["error"]


def test_long_pages_fit_the_input_guardrail():
    page = "מבוא " * 60 + "מחיר ₪1,179 כולל מע\"מ " + "פרטים " * 300
    view = nodes._price_view(page)
    assert "₪1,179" in view and len(view) < 400
    assert len(nodes._fit([page] * 8)) <= nodes._MAX_CONTEXT_CHARS
