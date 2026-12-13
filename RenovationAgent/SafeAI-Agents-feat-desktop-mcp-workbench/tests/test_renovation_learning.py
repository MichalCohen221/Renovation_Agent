"""Learning from web answers: what is kept, what is not, and that it is found next time."""

import pytest

from core.agents.renovation import graph, knowledge, learning, nodes
from core.runtime.orchestrator import run_agent
from core.tools.web import SearchResult

Q = "איך מתקינים פרגולת עץ על מרפסת?"
URL = "https://www.pergola-shop.co.il/guide"
BODY = """- מסמנים את מיקום העמודים ובודקים שהרצפה מפולסת.
- מקבעים בסיסי מתכת לרצפה בעזרת עוגנים, ומרכיבים עליהם את העמודים.
- מחברים את הקורות הראשיות, ואז את קורות המשנה במרווחים שווים.
- מורחים על העץ שמן או לכה להגנה מפני שמש וגשם."""
REPLY = (f"# התקנת פרגולת עץ במרפסת\n\n{BODY}\n- המחיר הוא 3,000 ש\"ח למטר.\n"
         "- כדאי לקנות ב-pergola-shop.co.il.")


@pytest.fixture
def base(tmp_path, monkeypatch):
    (tmp_path / "grass.md").write_text(knowledge.render_doc(
        {"title": "דשא", "volatility": "static", "updated": "2026-12-12"},
        "דשא סינטטי מניחים על מצע מהודק."), encoding="utf-8")
    monkeypatch.setattr(knowledge, "CORPUS_DIR", tmp_path)
    monkeypatch.setattr(graph, "_INDEX", knowledge.build_index())
    return tmp_path


@pytest.fixture
def run(base, monkeypatch):
    """The real graph with a scripted model. `go.replies` can be changed by a test."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    replies = {"classify": '{"route": "knowledge", "product": "", "question": ""}',
               "answer_knowledge": "כך מתקינים פרגולה.", "learn_knowledge": REPLY}
    monkeypatch.setattr(nodes, "_ask", lambda state, node, **kw: (replies[node], {}, None))
    monkeypatch.setattr(nodes, "_search", lambda *a, **kw: (
        [SearchResult(title="מדריך", url=URL, snippet="טקסט")], {}, None))

    def go(question=Q, history=None, **kw):
        final = run_agent(graph.make_agent(mock=False, **kw), question, history=history)
        final["nodes"] = [e["node"] for e in final["trace"] if e["type"] == "node_end"]
        return final
    go.replies = replies
    return go


def test_second_time_is_answered_from_the_base(run, base):
    first = run()
    assert "web_fallback" in first["nodes"]
    assert first["learned"]["title"] == "התקנת פרגולת עץ במרפסת"

    again = run("איך מתקינים פרגולת עץ על המרפסת")       # not letter for letter
    assert again["kb_hit"] is True
    assert "web_fallback" not in again["nodes"] and "learn_knowledge" not in again["nodes"]
    assert "עוגנים" in again["retrieved"]

    meta, body = knowledge.parse_doc(next((base / "learned").glob("*.md")).read_text("utf-8"))
    assert (meta["volatility"], meta["question"], meta["sources"]) == ("static", Q, [URL])
    assert "ש\"ח" not in body and "pergola-shop" not in body    # no prices, no shops
    assert knowledge.stale_docs(base, 0) == []                   # not part of the refresh


def test_nothing_durable_is_not_saved(run):
    for reply in ("NOTHING", "# מחירי פרגולות\n" + BODY, "# x\nקצר"):
        run.replies["learn_knowledge"] = reply
        assert "learned" not in run()
    assert learning.learned_docs() == []


def test_questions_about_changing_things_are_not_learned(run):
    for q in ("אילו צבעי ברזים הכי פופולריים?", "מה חדש השנה בפרגולות?", "איפה לקנות פרגולה?"):
        assert "learned" not in run(q)
    assert learning.is_lasting(Q) and learning.is_lasting("מה צריך בשביל להחליף אסלה?")


def test_same_knowledge_is_not_added_twice(run):
    run()
    assert learning.save("מה השלבים בבניית סככה?", "סככה", BODY, []) is None
    again = learning.save(Q, "שם אחר", BODY + "\n- בודקים שוב.", [])
    assert [d["id"] for d in learning.learned_docs()] == [again["id"]]   # one file


def test_follow_up_is_saved_as_a_full_question(run):
    history = [{"role": "user", "content": "ספר לי על פרגולות עץ"},
               {"role": "assistant", "content": "..."}]
    run.replies["classify"] = "not json"                         # what "it" is stays unknown
    assert "learned" not in run("איך מתקינים אותה בשיפוץ?", history)
    run.replies["classify"] = '{"route": "knowledge", "product": "", "question": "%s"}' % Q
    assert run("ואיך מתקינים אותה?", history)["learned"]
    assert learning.learned_docs()[0]["question"] == Q


def test_demo_and_model_comparison_never_write(base, run):
    run_agent(graph.make_agent(mock=True), "איך מחדשים פרגולה מעץ?")
    assert "learned" not in run(model="x/y")
    assert not (base / "learned").exists()


def test_learned_topics_are_listed_and_deleted(run, base):
    from fastapi.testclient import TestClient

    from core.server.app import app, current_user
    run()
    app.dependency_overrides[current_user] = lambda: "a@example.com"
    try:
        client = TestClient(app)
        doc = client.get("/renovation/knowledge").json()["learned"][0]
        assert doc["sources"] == [URL] and "עוגנים" in doc["content"]
        assert client.delete("/renovation/knowledge/learned/grass").status_code == 404
        assert client.delete(f"/renovation/knowledge/learned/{doc['id']}").status_code == 200
    finally:
        app.dependency_overrides.clear()
    assert (base / "grass.md").exists()
    assert "web_fallback" in run()["nodes"]                      # forgotten: searched again
