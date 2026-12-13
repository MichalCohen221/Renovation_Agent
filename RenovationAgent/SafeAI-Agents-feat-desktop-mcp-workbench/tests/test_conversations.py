"""Saved conversations: they survive a restart, belong to one user, and go only on request."""

import uuid

import pytest
from fastapi.testclient import TestClient

from core.server.app import app, current_user

ID = str(uuid.uuid4())
TURNS = [{"id": 1, "question": "כמה עולה כיור?",
          "result": {"final_answer": "₪279", "offers": [{"price": 279}]}}]


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_AGENTS_HOME", str(tmp_path))
    user = {"email": "a@example.com"}
    app.dependency_overrides[current_user] = lambda: user["email"]
    c = TestClient(app)
    c.user = user
    yield c
    app.dependency_overrides.clear()


def _save(client, conversation_id=ID, title="כיור", turns=TURNS):
    return client.put(f"/renovation/conversations/{conversation_id}",
                      json={"title": title, "turns": turns})


def test_conversation_is_kept_whole(client):
    assert _save(client).status_code == 200
    created = client.get("/renovation/conversations").json()["conversations"][0]["created"]
    _save(client, turns=TURNS * 2)
    again = TestClient(app)                                   # nothing is held in memory
    listed = again.get("/renovation/conversations").json()["conversations"]
    assert [(c["id"], c["title"], c["count"], c["created"]) for c in listed] == \
        [(ID, "כיור", 2, created)]
    assert again.get(f"/renovation/conversations/{ID}").json()["turns"] == TURNS * 2


def test_each_user_sees_only_their_own(client):
    _save(client)
    client.user["email"] = "b@example.com"
    assert client.get("/renovation/conversations").json()["conversations"] == []
    assert client.get(f"/renovation/conversations/{ID}").status_code == 404
    assert client.delete(f"/renovation/conversations/{ID}").status_code == 404


def test_delete_removes_only_the_named_one(client):
    other = str(uuid.uuid4())
    _save(client)
    _save(client, other)
    assert client.delete(f"/renovation/conversations/{ID}").status_code == 200
    assert [c["id"] for c in client.get("/renovation/conversations").json()["conversations"]] \
        == [other]


def test_bad_ids_and_damaged_files(client, tmp_path):
    assert _save(client, "workspace").status_code == 404
    assert _save(client, "..%5C..%5Cusers").status_code == 404
    _save(client)
    folder = next((tmp_path / "conversations").iterdir())
    (folder / f"{uuid.uuid4()}.json").write_text("{half", encoding="utf-8")
    assert len(client.get("/renovation/conversations").json()["conversations"]) == 1


def test_workspace_round_trip(client):
    assert client.get("/renovation/workspace").json() == {}
    data = {"list": {"text": "כיור", "rows": []}, "usage": {"classify": {"input_tokens": 5}}}
    assert client.put("/renovation/workspace", json=data).status_code == 200
    assert client.get("/renovation/workspace").json() == data
    assert client.get("/renovation/conversations").json()["conversations"] == []
