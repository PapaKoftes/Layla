"""Hybrid memory search never returns Layla's own reflection rows.

Live (Qwen4): "Recall what you remember about aluminum" listed "Reflection (Recall what you remember about
aluminum.): Worked: ..." rows. The SQL/BM25 side excluded source='reflection_engine'; the vector side returned the
same rows by content, without their source.
"""
from layla.memory import vector_store as vs


def test_vector_hits_that_are_reflections_are_dropped(monkeypatch):
    rows = [
        {"content": "Reflection (Recall aluminum): Worked: memory_command | outcome_score=0.8"},
        {"content": "6061 aluminium machines well at 0.05 mm/tooth", "source": ""},
        {"content": "x", "source": "reflection_engine"},
        {"content": "The spindle is 24k rpm"},
    ]
    monkeypatch.setattr(vs, "retrieval_fusion_mode", lambda: "rrf")
    monkeypatch.setattr(vs, "embed", lambda q: [0.0])
    monkeypatch.setattr(vs, "search_similar", lambda vec, k=5: list(rows))
    monkeypatch.setattr(vs, "_get_bm25_index", lambda: (None, []))
    out = vs.search_hybrid("aluminum", k=3)
    assert [r["content"] for r in out] == ["6061 aluminium machines well at 0.05 mm/tooth", "The spindle is 24k rpm"]


def test_the_sql_side_and_the_vector_side_share_one_rule():
    from layla.memory import data_migrations, internal_rows, learnings

    assert learnings.INTERNAL_LEARNING_SOURCES is internal_rows.INTERNAL_LEARNING_SOURCES
    assert data_migrations._LEGACY_INTERNAL_PREFIXES is internal_rows.INTERNAL_CONTENT_PREFIXES


def test_the_full_pipeline_drops_reflections_that_arrive_through_fts(monkeypatch):
    from layla.memory import db

    monkeypatch.setattr(vs, "search_hybrid", lambda q, k=20, coding_boost=False: [{"id": 1, "content": "plate is 6 mm"}])
    monkeypatch.setattr(db, "search_learnings_fts", lambda q, n=20: [
        {"id": 2, "content": "Reflection ([Active workspace: C:/ws] plate): Worked: x"}, {"id": 1, "content": "plate is 6 mm"}])
    out = vs.search_memories_full("plate", k=5, use_rerank=False, use_confidence_boost=False, use_hyde=False)
    assert out, "PROBE BROKEN: nothing returned"
    assert not any(str(r.get("content", "")).startswith("Reflection (") for r in out), out
