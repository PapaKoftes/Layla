"""Background upkeep must not lose what the user said: old chats, and memories it merges."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

AGENT = Path(__file__).resolve().parent.parent
OLD = (datetime.now(timezone.utc) - timedelta(days=800)).isoformat()


def _old_message():
    from layla.memory.db_connection import _conn

    with _conn() as db:
        db.execute("INSERT INTO conversations (id, created_at, updated_at) VALUES (?,?,?)", ("c-old", OLD, OLD))
        db.execute("INSERT INTO conversation_messages (id, conversation_id, role, content, created_at) VALUES (?,?,?,?,?)",
                   ("m-old", "c-old", "user", "an old message", OLD))
        db.execute("INSERT INTO operator_journal (created_at, entry_type, content) VALUES (?,?,?)", (OLD, "note", "old"))
        db.commit()


def _left(table):
    from layla.memory.db_connection import _conn

    with _conn() as db:
        return db.execute(f"SELECT COUNT(*) FROM {table} WHERE created_at = ?", (OLD,)).fetchone()[0]


@pytest.mark.parametrize("cfg", [
    {},
    {"retention_conversation_messages_days": 90, "retention_conversation_messages_max_rows": 200000},
    json.loads((AGENT / "runtime_config.example.json").read_text(encoding="utf-8")),
], ids=["no setting", "old template", "new template"])
def test_old_chats_and_journal_are_kept(isolated_db, cfg):
    from services.memory.memory_consolidation import apply_retention_policies

    _old_message()
    assert apply_retention_policies(cfg)["ok"] is True
    assert _left("conversation_messages") == 1
    assert _left("operator_journal") == 1


def test_a_limit_the_user_chose_still_works(isolated_db):
    from services.memory.memory_consolidation import apply_retention_policies

    _old_message()
    apply_retention_policies({"retention_conversation_messages_days": 30})
    assert _left("conversation_messages") == 0


@pytest.mark.parametrize("a,b", [
    ("Моя сестра живёт в Берлине", "Сервер перезагружается каждую ночь"),
    ("我的妹妹住在柏林", "服务器每天晚上重启"),
    ("أختي تعيش في برلين", "الخادم يعيد التشغيل كل ليلة"),
    ("मेरी बहन बर्लिन में रहती है", "सर्वर हर रात फिर से चालू होता है"),
    ("🙂🙂", "!!!"),
])
def test_unrelated_memories_are_not_merged(a, b):
    from layla.memory.distill import _group_similar

    assert _group_similar([{"id": 1, "content": a}, {"id": 2, "content": b}]) == []


def test_the_same_russian_fact_is_still_merged():
    from layla.memory.distill import _group_similar

    a = "Любимый цвет пользователя сейчас синий"
    assert len(_group_similar([{"id": 1, "content": a}, {"id": 2, "content": a.replace("синий", "зелёный")}])) == 1


def test_a_different_sentence_without_spaces_is_not_dropped():
    from layla.memory.distill import _summarize_group

    s = _summarize_group([{"id": 1, "content": "我的妹妹住在柏林", "created_at": "2026-01-01"},
                          {"id": 2, "content": "服务器每天晚上重启", "created_at": "2026-01-02"}])
    assert "柏林" in s and "服务器" in s


@pytest.mark.parametrize("result,deleted,dropped", [
    (-1, [], ["new"]),            # refused: both originals and their vectors stay
    (9, [1, 2], ["a", "b"]),      # saved: the originals go
    (2, [1], ["new", "a"]),       # identical to an original: that one stays, with its vector
])
def test_originals_go_only_after_the_merged_memory_is_saved(monkeypatch, result, deleted, dropped):
    import layla.memory.db as db
    import layla.memory.vector_store as vs
    from layla.memory import distill
    from services.memory import memory_router

    gone, vectors, order = [], [], []
    monkeypatch.setattr(memory_router, "save_learning", lambda **k: order.append("save") or result)
    monkeypatch.setattr(db, "delete_learnings_by_id", lambda ids: (order.append("delete"), gone.extend(ids)))
    monkeypatch.setattr(vs, "embed", lambda t: [0.0])
    monkeypatch.setattr(vs, "add_vector", lambda v, m: "new")
    monkeypatch.setattr(vs, "delete_vectors_by_ids", lambda ids: vectors.extend(ids))
    group = [{"id": 1, "content": "The build server restarts at two", "embedding_id": "a"},
             {"id": 2, "content": "The build server restarts at three", "embedding_id": "b"}]
    out = distill._merge_groups([group])
    assert gone == deleted and vectors == dropped
    assert out["removed"] == len(deleted)
    assert order[0] == "save"
