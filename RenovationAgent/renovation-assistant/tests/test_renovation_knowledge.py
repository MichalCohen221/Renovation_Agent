"""Knowledge base: retrieval, staleness (4-month refresh) and the HITL refresh gate."""

import datetime as dt

from core.agents.registry import get_agent
from core.agents.renovation import knowledge
from core.runtime.orchestrator import run_agent


def _write(path, volatility, updated, body="תוכן"):
    path.write_text(knowledge.render_doc(
        {"title": path.stem, "volatility": volatility, "updated": updated}, body),
        encoding="utf-8")


def test_front_matter_is_not_indexed():
    chunks = knowledge.load_kb_chunks()
    assert chunks
    assert not any("volatility:" in c.text for c in chunks)


def test_knowledge_question_answered_from_kb():
    final = run_agent(get_agent("renovation", mock=True), "איזה גבס מתאים לחדר רחצה?")
    assert final["route"] == "knowledge"
    assert final["kb_hit"] is True
    assert any("גבס" in s for s in final["sources"])


def test_only_old_volatile_docs_are_stale(tmp_path):
    _write(tmp_path / "trends.md", "volatile", "2026-01-01")
    _write(tmp_path / "fresh.md", "volatile", "2026-11-01")
    _write(tmp_path / "static.md", "static", "2020-01-01")
    stale = knowledge.stale_docs(tmp_path, 120, today=dt.date(2026, 12, 9))
    assert [d["title"] for d in stale] == ["trends"]


def test_refresh_writes_only_after_approval(tmp_path, monkeypatch):
    doc = tmp_path / "trends.md"
    _write(doc, "volatile", "2026-01-01", "ישן")
    monkeypatch.setattr(knowledge, "CORPUS_DIR", tmp_path)
    monkeypatch.setattr(knowledge, "_draft_updates", lambda s, **kw: {"drafts": [
        {"path": str(doc), "title": "trends", "content": "חדש", "sources": []}]})

    asked = []
    result = knowledge.run_refresh(lambda p: asked.append(p) or False)
    assert asked and asked[0]["docs"] == ["trends"]      # the graph stopped and asked
    assert result.get("approved") is False
    assert "ישן" in doc.read_text(encoding="utf-8")       # declined -> untouched

    result = knowledge.run_refresh(lambda p: True)
    assert result["written"] == ["trends"]
    assert doc.read_text(encoding="utf-8") == "חדש"


def test_refresh_in_mock_mode_never_writes(tmp_path, monkeypatch):
    doc = tmp_path / "trends.md"
    _write(doc, "volatile", "2026-01-01", "ישן")
    monkeypatch.setattr(knowledge, "CORPUS_DIR", tmp_path)
    result = knowledge.run_refresh(lambda p: True, mock=True)
    assert result["skipped"] and not result.get("written")
    assert "ישן" in doc.read_text(encoding="utf-8")


def test_cost_report_free_model_has_theoretical_cost():
    from core.agents.renovation import costs
    rep = costs.cost_report({"answer": {"model": "x/y:free", "input_tokens": 1000,
                                        "output_tokens": 500}})
    assert rep["total_actual"] == 0
    assert rep["total_theoretical"] > 0
    assert rep["input_tokens"] == 1000


def test_kb_self_check_falls_back_to_web(monkeypatch):
    """If the model says the KB passages don't answer, the graph searches the web."""
    from core.agents.renovation import nodes
    calls = []

    def fake_ask(state, node, **kw):
        calls.append(state.get("kb_hit"))
        if state.get("kb_hit"):
            return nodes.NO_KB_ANSWER, {}, None
        return "תשובה מהרשת", {}, None

    monkeypatch.setattr(nodes, "_ask", fake_ask)
    final = run_agent(get_agent("renovation", mock=True), "איזה גבס מתאים לחדר רחצה?")
    nodes_run = [e["node"] for e in final["trace"] if e["type"] == "node_end"]
    assert nodes_run.count("answer_knowledge") == 2
    assert "web_fallback" in nodes_run
    assert final["final_answer"] == "תשובה מהרשת"
