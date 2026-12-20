"""Learnings and spaced-repetition helpers (SQLite)."""
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from layla.memory.db_connection import _conn
from layla.memory.migrations import migrate
from layla.time_utils import utcnow

logger = logging.getLogger("layla")

_rate_lock = threading.Lock()
_recent_learning_ts: deque[float] = deque()

# Bounded background worker for per-save side tasks (graph expansion + consistency flagging). Each save
# used to spawn TWO fresh UNBOUNDED daemon threads; a burst of explicit "remember this" saves
# (bypass_rate_limit skips the anti-spam window) could spawn hundreds and exhaust the thread table. A
# small shared pool caps live workers to _BG_WORKERS; excess tasks queue and run as slots free.
_BG_WORKERS = 2
_bg_pool = ThreadPoolExecutor(max_workers=_BG_WORKERS, thread_name_prefix="learning-bg")


def _submit_bg(fn) -> None:
    """Best-effort background submit; never let scheduling failure break a save."""
    try:
        _bg_pool.submit(fn)
    except Exception:
        pass


# ── encryption-at-rest for `sensitive` learnings (BL-020) ────────────────────
# decrypt() is a transparent no-op on plaintext, so wrapping every read is safe for
# legacy rows; maybe_encrypt() only encrypts when the flag is on AND privacy=sensitive,
# so with the feature off nothing changes.
def _dec(v):
    """Decrypt a stored content value (no-op for plaintext / when unavailable)."""
    try:
        from services.memory.memory_encryption import decrypt
        return decrypt(v)
    except Exception:
        return v


def _decrypt_rows(rows: list[dict], key: str = "content") -> list[dict]:
    for r in rows:
        if isinstance(r, dict) and r.get(key):
            r[key] = _dec(r[key])
    return rows


# ── learnings ──────────────────────────────────────────────────────────────

def save_learning(
    content: str,
    kind: str = "fact",
    embedding_id: str = "",
    confidence: float = 0.5,
    source: str = "",
    score: float = 1.0,
    tags: str = "",
    aspect_id: str = "",
    privacy_level: str = "",
    min_length: int | None = None,
    bypass_rate_limit: bool = False,
) -> int:
    """Save a learning. Uses content_hash for dedup. confidence: 0.9 study, 0.7 LLM, 0.4 heuristic.
    Hook: learning quality filter rejects short/uncertain entries; long content summarized before storing.
    `privacy_level="sensitive"` + the `encryption_at_rest_enabled` flag → content is encrypted at rest
    (BL-020): stored ciphertext, dedup still on plaintext hash, and the plaintext is kept OUT of the
    embedding + Elasticsearch index (FTS auto-indexes the opaque ciphertext, which cannot be searched).

    `bypass_rate_limit=True` skips the anti-spam window: the limiter exists to protect the DB +
    vector store from rapid-fire *automatic* learning writes (outcome/reinforcement), NOT to reject
    an intentional user command. An explicit "remember this" must never be starved by auto-saves that
    filled the window earlier in the same turn — that silently drops the one memory the user asked for."""
    migrate()
    # Simple in-process rate limit: protects DB + vector store from rapid-fire learning spam.
    # Best-effort only (resets on restart). Explicit user commands opt out (see bypass_rate_limit).
    if not bypass_rate_limit:
        try:
            limit = 20
            window_s = 60.0
            now = time.time()
            with _rate_lock:
                while _recent_learning_ts and (now - _recent_learning_ts[0]) > window_s:
                    _recent_learning_ts.popleft()
                if len(_recent_learning_ts) >= limit:
                    try:
                        from services.observability import log_learning_skipped
                        log_learning_skipped(reason="rate_limited")
                    except Exception:
                        pass
                    logger.debug("save_learning rate-limited (%d/%d in %.0fs window)", limit, limit, window_s)
                    return -1
                _recent_learning_ts.append(now)
        except Exception:
            pass
    try:
        from services.memory.learning_filter import filter_learning
        pass_filter, filtered, reason = filter_learning(content, min_length=min_length)
        if not pass_filter:
            try:
                from services.observability import log_learning_skipped
                log_learning_skipped(reason=reason or "filter_rejected")
            except Exception:
                pass
            return -1
        content = filtered or content
    except Exception:
        pass
    try:
        from layla.memory.distill import passes_learning_quality_gate

        ok_q, qscore = passes_learning_quality_gate(content)
        if not ok_q:
            try:
                from services.observability import log_learning_skipped

                log_learning_skipped(reason=f"quality_gate:{qscore:.2f}")
            except Exception:
                pass
            return -1
    except Exception:
        pass
    # BL-376: `correction` and `episodic` are first-class operator-memory types. Without them
    # in this tuple a typed write is SILENTLY coerced to "fact" and the per-type confidence/TTL
    # gate becomes unenforceable downstream (no error, no log — the type just disappears).
    learning_type = (
        kind if kind in ("fact", "preference", "strategy", "identity", "correction", "episodic") else "fact"
    )
    content_hash = hashlib.sha1(content.encode("utf-8", errors="replace")).hexdigest()  # PLAINTEXT hash (dedup)
    score = max(0.0, min(1.0, float(score)))
    tags_s = (tags or "").strip()[:500]
    # Encrypt at rest for sensitive content (BL-020). content_hash above stays plaintext so dedup
    # is unaffected; `stored_content` is what actually lands in the row (+ the FTS trigger).
    # `_classified_sensitive` = the content was *classified* sensitive (gates the vector/ES/consistency
    # exclusions); `_sensitive` = encryption actually produced ciphertext. RED-TEAM fix: the exclusions
    # MUST key on classification, not on encryption success — otherwise, in degraded mode (cipher
    # unavailable: cryptography missing / unwritable keyring), a classified secret is stored plaintext
    # (_sensitive=False) and was then EMBEDDED into the vector store + INDEXED into Elasticsearch as
    # plaintext, defeating the whole at-rest protection. Keep it out of the searchable indexes even
    # when we could not encrypt it (privacy over searchability). The one residual: the FTS trigger
    # indexes the `content` column, which is plaintext in degraded mode — documented, warned once.
    _classified_sensitive = str(privacy_level or "").lower() == "sensitive"
    stored_content = content
    _sensitive = False
    if _classified_sensitive:
        try:
            import runtime_safety
            from services.memory.memory_encryption import maybe_encrypt
            stored_content = maybe_encrypt(content, privacy_level, runtime_safety.load_config())
            _sensitive = stored_content != content
        except Exception:
            stored_content = content
            _sensitive = False
    with _conn() as db:
        try:
            has_hash = any(r[1] == "content_hash" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
        except Exception:
            has_hash = False
        try:
            has_tags = any(r[1] == "tags" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
        except Exception:
            has_tags = False
        if has_hash:
            row = db.execute("SELECT id FROM learnings WHERE content_hash=? AND content_hash!=''", (content_hash,)).fetchone()
            if row:
                return row[0]
        try:
            if has_tags:
                cur = db.execute(
                    """INSERT INTO learnings (content, type, created_at, embedding_id, learning_type, confidence, source, content_hash, score, tags)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        stored_content,
                        learning_type,
                        utcnow().isoformat(),
                        embedding_id,
                        learning_type,
                        confidence,
                        source,
                        content_hash,
                        score,
                        tags_s,
                    ),
                )
            else:
                cur = db.execute(
                    """INSERT INTO learnings (content, type, created_at, embedding_id, learning_type, confidence, source, content_hash, score)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (stored_content, learning_type, utcnow().isoformat(), embedding_id, learning_type, confidence, source, content_hash, score),
                )
        except sqlite3.OperationalError:
            cur = db.execute(
                "INSERT INTO learnings (content, type, created_at, embedding_id, learning_type) VALUES (?,?,?,?,?)",
                (stored_content, learning_type, utcnow().isoformat(), embedding_id, learning_type),
            )
        db.commit()
        rid = cur.lastrowid
        if rid and int(rid) > 0:
            # P1-9: dual-write consistency — if no embedding_id yet, try ChromaDB write now.
            # BL-020: never embed classified-sensitive content (the vector leaks its meaning) —
            # gate on classification, not encryption success, so degraded mode can't slip it in.
            if not embedding_id and not _classified_sensitive:
                try:
                    from layla.memory.vector_store import add_vector, embed
                    vec = embed(content)
                    meta = {"content": content, "type": learning_type}
                    if tags_s:
                        meta["tags"] = tags_s
                    new_eid = add_vector(vec, meta)
                    if new_eid:
                        db.execute("UPDATE learnings SET embedding_id=? WHERE id=?", (new_eid, int(rid)))
                        db.commit()
                except Exception as _vec_exc:
                    logger.warning("save_learning: ChromaDB write failed for learning %s, marking needs_reindex=1: %s", rid, _vec_exc)
                    try:
                        has_reindex_col = any(
                            r[1] == "needs_reindex" for r in db.execute("PRAGMA table_info(learnings)").fetchall()
                        )
                        if has_reindex_col:
                            db.execute("UPDATE learnings SET needs_reindex=1 WHERE id=?", (int(rid),))
                            db.commit()
                    except Exception:
                        pass
            asp = (aspect_id or "").strip()[:64]
            if asp:
                try:
                    has_asp_col = any(
                        r[1] == "aspect_id" for r in db.execute("PRAGMA table_info(learnings)").fetchall()
                    )
                except Exception:
                    has_asp_col = False
                if has_asp_col:
                    try:
                        db.execute("UPDATE learnings SET aspect_id=? WHERE id=?", (asp, int(rid)))
                        db.commit()
                    except Exception:
                        pass
            # BL-020: persist the privacy level so privacy-filtered retrieval (memory_router)
            # and exports see it. Column has DEFAULT 'public'; only write when non-default.
            _pl = str(privacy_level or "").strip().lower()
            if _pl and _pl != "public":
                try:
                    has_priv_col = any(
                        r[1] == "privacy_level" for r in db.execute("PRAGMA table_info(learnings)").fetchall()
                    )
                    if has_priv_col:
                        db.execute("UPDATE learnings SET privacy_level=? WHERE id=?", (_pl, int(rid)))
                        db.commit()
                except Exception:
                    pass
            if not _classified_sensitive:  # BL-020: keep classified-sensitive content out of external indexes (even if unencrypted)
                try:
                    import runtime_safety

                    # Route through the search_router fan-out, which indexes EVERY enabled external
                    # backend (Meilisearch + Elasticsearch), each gated on its own *_enabled flag.
                    # Previously this called elasticsearch_bridge.index_learning directly, so a user who
                    # selected search_backend=meilisearch indexed nothing there and search silently fell
                    # back to FTS — half of the "backend selection is a config lie" finding.
                    from services.retrieval.search_router import index_learning

                    index_learning(
                        runtime_safety.load_config(),
                        rid=int(rid),
                        text=content,
                        tags=tags_s,
                        source=source or "learning",
                    )
                except Exception:
                    pass
        try:
            from services.observability import log_learning_saved
            log_learning_saved(content_preview=content[:80], source=source or "db")
        except Exception:
            pass
        # Layla v3: maturity XP for saved learnings (best-effort; never raise).
        if rid and int(rid) > 0:
            try:
                from services.personality.maturity_engine import award_xp

                award_xp(10, reason=f"learning_saved:{learning_type}")
            except Exception:
                pass
        # Section 5: graph expansion in background (bounded pool, non-blocking)
        if rid and content:
            def _expand(_c=content):
                try:
                    from services.memory.graph_learning import expand_graph_from_learning
                    expand_graph_from_learning(_c)
                except Exception:
                    pass
            _submit_bg(_expand)
        # Memory self-consistency guard: flag (don't block) if this new learning likely
        # contradicts a stored one, for later reconcile. Non-blocking; skip classified-sensitive.
        if rid and content and not _classified_sensitive:
            def _consistency(_c=content, _rid=int(rid)):
                try:
                    from services.memory.consistency_guard import check_and_flag
                    check_and_flag(_c, new_id=_rid)
                except Exception:
                    pass
            _submit_bg(_consistency)
        try:
            from services.memory.personal_knowledge_graph import invalidate_personal_graph
            invalidate_personal_graph()
        except Exception:
            pass
        return rid


class _AspectLearningPreference:
    """The learning_type an aspect's recall leans toward: personalities/<id>.json "learning_type"."""

    def get(self, aspect_id: str, default: str = "fact") -> str:
        try:
            from services.personality.aspect_data import aspect_value

            v = aspect_value(aspect_id, "learning_type", default=None)
        except Exception:
            v = None
        return str(v) if v else default


_ASPECT_LEARNING_PREFERENCE = _AspectLearningPreference()


def count_learnings() -> int:
    """Return total number of stored learnings quickly."""
    migrate()
    with _conn() as db:
        row = db.execute("SELECT COUNT(*) AS c FROM learnings").fetchone()
        return int(row["c"]) if row and row["c"] is not None else 0


# Per-turn agent bookkeeping ("Reflection (<goal>): Worked: … | outcome_score=0.85") is stored in learnings for
# self_improvement's own SQL mining, but it is NOT a memory about the operator. Recalled into prompts it
# poisoned answers live: a reply was literally "list_dir succeeded; Task completed | Failed: None | …", and a
# file question was answered with a token lifted from unrelated stored text. Excluded from recall reads.
from layla.memory.internal_rows import INTERNAL_LEARNING_SOURCES  # noqa: E402 - one owner: internal_rows.py

_NOT_INTERNAL_SQL = "COALESCE({p}source,'') NOT IN (" + ",".join(f"'{s}'" for s in INTERNAL_LEARNING_SOURCES) + ")"


def _has_source_col(db) -> bool:
    try:
        return any(r[1] == "source" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
    except Exception:
        return False


def get_recent_learnings(n: int = 30, aspect_id: str | None = None, min_score: float | None = None) -> list[dict]:
    """Recent learnings. If aspect_id given, prefer learning_type: Echo->preference, Morrigan->strategy, Nyx->fact."""
    migrate()
    with _conn() as db:
        try:
            has_lt = any(r[1] == "learning_type" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
            has_conf = any(r[1] == "confidence" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
            has_asp_col = any(r[1] == "aspect_id" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
        except Exception:
            has_lt = False
            has_conf = False
            has_asp_col = False
        sel = "id, content, type, created_at, embedding_id"
        if has_conf:
            sel += ", confidence"
        if has_asp_col:
            sel += ", aspect_id"
        has_score = any(r[1] == "score" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
        if has_score:
            sel += ", score"
        score_filter = ""
        args: list = []
        if has_score and min_score is not None:
            score_filter = " WHERE COALESCE(score, 1.0) >= ?"
            args.append(float(min_score))
        asp_extra = ""
        asp_args: list = []
        if has_asp_col and aspect_id:
            a = aspect_id.strip().lower()
            if a:
                if " WHERE " in score_filter:
                    asp_extra = " AND (COALESCE(aspect_id,'') = '' OR LOWER(aspect_id) = ?)"
                else:
                    asp_extra = " WHERE (COALESCE(aspect_id,'') = '' OR LOWER(aspect_id) = ?)"
                asp_args.append(a)
        combined_where = score_filter + asp_extra
        if _has_source_col(db):
            combined_where += (" AND " if combined_where else " WHERE ") + _NOT_INTERNAL_SQL.format(p="")
        if not has_lt or not aspect_id:
            rows = db.execute(
                f"SELECT {sel} FROM learnings{combined_where} ORDER BY id DESC LIMIT ?",
                tuple(args + asp_args + [n]),
            ).fetchall()
        else:
            pref = _ASPECT_LEARNING_PREFERENCE.get(aspect_id.lower(), "fact")
            sel_lt = sel + ", learning_type" if has_lt else sel
            rows = db.execute(
                f"""SELECT {sel_lt} FROM learnings
                   {combined_where}
                   ORDER BY CASE WHEN learning_type = ? THEN 0 ELSE 1 END, id DESC LIMIT ?""",
                tuple(args + asp_args + [pref, n]),
            ).fetchall()
        result = [dict(r) for r in reversed(rows)]
        for r in result:
            if r.get("content"):
                r["content"] = _dec(r["content"])  # BL-020: transparent decrypt (no-op for plaintext)
            if "learning_type" not in r and "type" in r:
                r["learning_type"] = r["type"]
            if has_conf:
                r["adjusted_confidence"] = _apply_confidence_decay(r.get("confidence"), r.get("created_at", ""))
        return result


def _apply_confidence_decay(confidence: float, created_at: str) -> float:
    """Age-based decay: adjusted = confidence * exp(-age_days/180)."""
    import math
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        from datetime import timezone
        dt_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
        age_days = (utcnow() - dt_utc).total_seconds() / 86400.0
    except Exception:
        age_days = 0.0
    conf = float(confidence) if confidence is not None else 0.5
    return conf * math.exp(-age_days / 180.0)


def _fts_match_query(query: str) -> str:
    """Build an FTS5 MATCH expression from a natural-language query.

    The whole string used to be wrapped in double quotes, which is an FTS5 *phrase* query — it
    matches only when the exact contiguous phrase appears in the document. So a real question like
    "where is the zephyr deploy runbook" matched NOTHING against the fact "The zephyr deploy runbook
    lives at …", because the interrogative prefix is not in the stored text. Keyword recall was
    therefore useless for questions, and the only path that ever worked was semantic (embedder) —
    which is exactly the recall that silently vanishes on a cold-cache / offline box.

    Instead OR the significant terms, each quoted so FTS operators inside a token are neutralised.
    Overlap on any distinctive term (e.g. "zephyr") now matches, and BM25 `rank` still orders by
    relevance and down-weights common words. Falls back to the quoted phrase if no usable token
    survives (e.g. a query of only punctuation)."""
    import re as _re

    toks = [t for t in _re.findall(r"[^\W_]+", query or "", flags=_re.UNICODE) if len(t) >= 2]
    if not toks:
        return '"' + (query or "").replace('"', '""') + '"'
    return " OR ".join('"' + t.replace('"', '""') + '"' for t in toks)


def search_learnings_fts(query: str, n: int = 20, aspect_id: str | None = None) -> list[dict]:
    """
    FTS5 full-text search over learnings using Porter stemmer + unicode tokenization.
    Falls back to LIKE search if FTS5 table is missing.
    Returns list of matching learning dicts ordered by relevance (BM25 rank).
    Applies age-based confidence decay for retrieval scoring.
    """
    migrate()
    with _conn() as db:
        try:
            has_conf = any(r[1] == "confidence" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
            has_asp_col = any(r[1] == "aspect_id" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
            sel = "l.id, l.content, l.type, l.created_at"
            if has_conf:
                sel += ", l.confidence"
            asp = (aspect_id or "").strip().lower()
            asp_sql = ""
            asp_args: list = []
            if has_asp_col and asp:
                asp_sql = " AND (COALESCE(l.aspect_id,'') = '' OR LOWER(l.aspect_id) = ?)"
                asp_args.append(asp)
            if _has_source_col(db):
                asp_sql += " AND " + _NOT_INTERNAL_SQL.format(p="l.")
            rows = db.execute(
                f"""SELECT {sel}
                   FROM learnings l
                   JOIN learnings_fts f ON l.id = f.rowid
                   WHERE learnings_fts MATCH ?{asp_sql}
                   ORDER BY rank
                   LIMIT ?""",
                (_fts_match_query(query), *asp_args, n),
            ).fetchall()
            result = [dict(r) for r in rows]
            for r in result:
                if r.get("content"):
                    r["content"] = _dec(r["content"])  # BL-020
                conf = r.get("confidence")
                created = r.get("created_at", "")
                r["adjusted_confidence"] = _apply_confidence_decay(conf, created)
            return result
        except Exception:
            # Fallback: simple LIKE search
            try:
                has_conf = any(r[1] == "confidence" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
                has_asp_col = any(r[1] == "aspect_id" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
                sel = "id, content, type, created_at"
                if has_conf:
                    sel += ", confidence"
                asp = (aspect_id or "").strip().lower()
                like_asp = ""
                la: list = []
                if has_asp_col and asp:
                    like_asp = " AND (COALESCE(aspect_id,'') = '' OR LOWER(aspect_id) = ?)"
                    la.append(asp)
                if _has_source_col(db):
                    like_asp += " AND " + _NOT_INTERNAL_SQL.format(p="")
                rows = db.execute(
                    f"SELECT {sel} FROM learnings WHERE content LIKE ?{like_asp} LIMIT ?",
                    (f"%{query}%", *la, n),
                ).fetchall()
                result = [dict(r) for r in rows]
                for r in result:
                    if r.get("content"):
                        r["content"] = _dec(r["content"])  # BL-020
                    r["adjusted_confidence"] = _apply_confidence_decay(r.get("confidence"), r.get("created_at", ""))
                return result
            except Exception:
                return []


def save_outcome_evaluation(conversation_id: str, evaluation: dict) -> None:
    """Persist last structured outcome evaluation (survives restarts)."""
    if not isinstance(evaluation, dict):
        return
    cid = (conversation_id or "").strip() or "default"
    try:
        payload = json.dumps(evaluation, ensure_ascii=False)
    except Exception:
        return
    migrate()
    with _conn() as db:
        db.execute(
            "INSERT INTO outcome_evaluations(conversation_id, created_at, evaluation_json) VALUES (?, ?, ?)",
            (cid, utcnow().isoformat(), payload),
        )
        db.commit()


def get_last_outcome_evaluation_record(conversation_id: str) -> dict | None:
    """Return latest persisted outcome evaluation for a conversation id."""
    cid = (conversation_id or "").strip() or "default"
    migrate()
    with _conn() as db:
        row = db.execute(
            "SELECT evaluation_json FROM outcome_evaluations WHERE conversation_id = ? ORDER BY id DESC LIMIT 1",
            (cid,),
        ).fetchone()
        if not row:
            return None
        # sqlite3.Row has NO .get() — the old `row.get("evaluation_json")` raised AttributeError on
        # every real read (rows are sqlite3.Row, not tuple/list), so persisted outcome evaluations
        # were silently unreadable across a restart (the caller swallowed the error → None). Index 0
        # is safe for tuple/list AND sqlite3.Row, and the SELECT returns exactly evaluation_json.
        raw = row[0]
        if not raw:
            return None
        try:
            v = json.loads(raw)
            return dict(v) if isinstance(v, dict) else None
        except Exception:
            return None


def clear_outcome_evaluation(conversation_id: str) -> None:
    """Delete the persisted outcome evaluation(s) for a conversation.

    Makes ``SessionContext.clear_outcome_evaluation`` a TRUE clear. The table is append-only
    (``save_outcome_evaluation`` INSERTs; the getter reads the latest by id), so clearing only the
    in-memory copy would leave the durable row and ``get_last_outcome_evaluation_record`` would
    resurrect the value on the next read. Best-effort; never raises."""
    cid = (conversation_id or "").strip() or "default"
    try:
        migrate()
        with _conn() as db:
            db.execute("DELETE FROM outcome_evaluations WHERE conversation_id = ?", (cid,))
            db.commit()
    except Exception:
        pass


def get_learnings_by_embedding_ids(embedding_ids: list[str]) -> dict[str, dict]:
    """Look up confidence and created_at for learnings by embedding_id. Used for retrieval scoring."""
    if not embedding_ids:
        return {}
    migrate()
    result = {}
    with _conn() as db:
        try:
            has_conf = any(r[1] == "confidence" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
        except Exception:
            has_conf = False
        sel = "embedding_id, created_at"
        if has_conf:
            sel += ", confidence"
        placeholders = ",".join("?" * len(embedding_ids))
        rows = db.execute(
            f"SELECT {sel} FROM learnings WHERE embedding_id IN ({placeholders}) AND embedding_id != ''",
            tuple(embedding_ids),
        ).fetchall()
        for r in rows:
            # rows are sqlite3.Row (no .get); index by name, guarding the optional column.
            rid = r["embedding_id"]
            conf = r["confidence"] if has_conf else None
            created = r["created_at"] if "created_at" in r.keys() else ""
            result[rid] = {
                "confidence": float(conf) if conf is not None else 0.5,
                "created_at": created,
                "adjusted_confidence": _apply_confidence_decay(conf, created),
            }
    return result


def delete_learnings_by_id(ids: list) -> None:
    """Remove learnings by id list. Used by memory distillation."""
    if not ids:
        return
    migrate()
    placeholders = ",".join("?" * len(ids))
    with _conn() as db:
        try:
            rows = db.execute(
                f"SELECT embedding_id FROM learnings WHERE id IN ({placeholders}) AND embedding_id != ''",
                tuple(ids),
            ).fetchall()
            emb_ids = [
                (r[0] if isinstance(r, (tuple, list)) else r.get("embedding_id"))
                for r in rows
                if r
            ]
            emb_ids = [str(e).strip() for e in emb_ids if e]
        except Exception:
            emb_ids = []
        db.execute(f"DELETE FROM learnings WHERE id IN ({placeholders})", tuple(ids))
        db.commit()
    if emb_ids:
        try:
            from layla.memory.vector_store import delete_vectors_by_ids

            delete_vectors_by_ids(emb_ids)
        except Exception:
            pass


def clear_all_learnings() -> int:
    """Delete ALL learnings from the SQL table AND their vectors, so 'memory clear' is a TRUE wipe.

    Without the vector delete, retrieval (search_memories_full reads content straight from the vector
    store's metadata) resurrects supposedly-cleared memories verbatim — the durable 'forget everything'
    was a lie for every store except SQL. Returns the number of SQL rows deleted. Best-effort on the
    vector store (never lets a vector-store hiccup abort the SQL wipe)."""
    migrate()
    with _conn() as db:
        try:
            rows = db.execute("SELECT embedding_id FROM learnings WHERE embedding_id != ''").fetchall()
            emb_ids = [
                str(r[0] if isinstance(r, (tuple, list)) else r.get("embedding_id")).strip()
                for r in rows if r
            ]
            emb_ids = [e for e in emb_ids if e]
        except Exception:
            emb_ids = []
        deleted = db.execute("DELETE FROM learnings").rowcount
        db.commit()
    if emb_ids:
        try:
            from layla.memory.vector_store import delete_vectors_by_ids
            delete_vectors_by_ids(emb_ids)
        except Exception:
            pass
    return deleted


def get_learnings_due_for_review(limit: int = 10) -> list[dict]:
    """
    Return learnings due for spaced repetition review.
    next_review_at <= now or NULL; ordered by importance_score then created_at.
    """
    migrate()
    now = utcnow().isoformat()
    with _conn() as db:
        try:
            has_col = any(r[1] == "next_review_at" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
        except Exception:
            has_col = False
        if not has_col:
            return []
        rows = db.execute(
            """SELECT id, content, type, created_at, importance_score, next_review_at
               FROM learnings
               WHERE next_review_at IS NULL OR next_review_at <= ?
               ORDER BY COALESCE(importance_score, 0.5) DESC, created_at ASC
               LIMIT ?""",
            (now, limit),
        ).fetchall()
    return _decrypt_rows([dict(r) for r in rows])  # BL-020


def schedule_next_review(learning_id: int, interval_hours: float = 24.0) -> None:
    """Schedule next review for a learning at a FIXED offset. This function is not spaced repetition: the
    interval does not grow with recall quality and no per-item ease/reps state is kept.

    The adaptive SM-2 path for learnings DOES exist and is separate from this helper: `set_review_state`
    / `get_review_state` (below) persist per-item ease/interval/reps, `services.memory.spaced_repetition`
    is the single shared SM-2 implementation, and the scheduled review loop in `layla/scheduler/jobs.py`
    grades each due item and calls `sm2` -> `set_review_state`. Use those for adaptive scheduling; this
    flat-offset helper remains for callers that just want a plain next-review stamp."""
    migrate()
    from datetime import datetime, timedelta, timezone
    try:
        next_at = (datetime.now(timezone.utc) + timedelta(hours=interval_hours)).isoformat()
        with _conn() as db:
            db.execute("UPDATE learnings SET next_review_at = ? WHERE id = ?", (next_at, learning_id))
            db.commit()
    except Exception as e:
        logger.warning("schedule_next_review failed: %s", e)


def get_review_state(learning_id: int) -> dict:
    """Per-item SM-2 state (ease, interval_days, reps) for adaptive spaced repetition (BL-134).
    Returns sensible defaults (2.5 / 0 / 0) for a never-reviewed or pre-migration item."""
    migrate()
    default = {"ease": 2.5, "interval_days": 0, "reps": 0}
    try:
        with _conn() as db:
            cols = {r[1] for r in db.execute("PRAGMA table_info(learnings)").fetchall()}
            if not {"review_ease", "review_interval_days", "review_reps"} <= cols:
                return default
            row = db.execute(
                "SELECT review_ease, review_interval_days, review_reps FROM learnings WHERE id = ?",
                (learning_id,),
            ).fetchone()
        if not row:
            return default
        return {
            "ease": float(row[0]) if row[0] is not None else 2.5,
            "interval_days": int(row[1]) if row[1] is not None else 0,
            "reps": int(row[2]) if row[2] is not None else 0,
        }
    except Exception as e:
        logger.warning("get_review_state failed: %s", e)
        return default


def set_review_state(
    learning_id: int,
    *,
    ease: float,
    interval_days: int,
    reps: int,
    interval_hours: float | None = None,
) -> None:
    """Persist per-item SM-2 state and schedule the next review (BL-134). `interval_hours`
    overrides the next-review offset; defaults to interval_days * 24."""
    migrate()
    from datetime import datetime, timedelta, timezone
    hours = interval_hours if interval_hours is not None else max(0.0, float(interval_days)) * 24.0
    next_at = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
    try:
        with _conn() as db:
            cols = {r[1] for r in db.execute("PRAGMA table_info(learnings)").fetchall()}
            if {"review_ease", "review_interval_days", "review_reps"} <= cols:
                db.execute(
                    """UPDATE learnings
                       SET review_ease = ?, review_interval_days = ?, review_reps = ?, next_review_at = ?
                       WHERE id = ?""",
                    (float(ease), int(interval_days), int(reps), next_at, learning_id),
                )
            else:  # pre-migration fallback: at least schedule the next review
                db.execute("UPDATE learnings SET next_review_at = ? WHERE id = ?", (next_at, learning_id))
            db.commit()
    except Exception as e:
        logger.warning("set_review_state failed: %s", e)


def set_learning_importance(learning_id: int, score: float) -> None:
    """Set importance_score (0-1) for a learning. Higher = more likely to persist."""
    migrate()
    score = max(0.0, min(1.0, score))
    try:
        with _conn() as db:
            has_col = any(r[1] == "importance_score" for r in db.execute("PRAGMA table_info(learnings)").fetchall())
            if has_col:
                db.execute("UPDATE learnings SET importance_score = ? WHERE id = ?", (score, learning_id))
                db.commit()
    except Exception as e:
        logger.warning("set_learning_importance failed: %s", e)


def get_top_learnings_for_planning(limit: int = 5, *, min_confidence: float = 0.66) -> list[dict]:
    """
    Return top learnings to inject as binding priors for planning.
    Heuristic: high confidence first, then high importance_score, then recency.
    """
    migrate()
    lim = max(1, min(20, int(limit or 5)))
    mc = float(min_confidence)
    try:
        with _conn() as db:
            cols = [r[1] for r in db.execute("PRAGMA table_info(learnings)").fetchall()]
            has_conf = "confidence" in cols
            has_imp = "importance_score" in cols
            sel = "id, content, type, created_at"
            if has_conf:
                sel += ", confidence"
            if has_imp:
                sel += ", importance_score"
            where = "WHERE content IS NOT NULL AND TRIM(content) != ''"
            args: list = []
            if has_conf:
                where += " AND COALESCE(confidence, 0.5) >= ?"
                args.append(mc)
            order = []
            if has_conf:
                order.append("COALESCE(confidence, 0.5) DESC")
            if has_imp:
                order.append("COALESCE(importance_score, 0.5) DESC")
            order.append("created_at DESC")
            sql = f"SELECT {sel} FROM learnings {where} ORDER BY {', '.join(order)} LIMIT ?"
            args.append(lim)
            rows = db.execute(sql, tuple(args)).fetchall()
            return _decrypt_rows([dict(r) for r in rows])  # BL-020
    except Exception:
        return []


def reindex_failed_learnings() -> int:
    """P1-9: re-embed learnings whose ChromaDB write failed (needs_reindex=1).

    Queries up to 50 rows, re-embeds each, and writes to ChromaDB.
    On success, clears needs_reindex and updates embedding_id.
    Returns count of successfully reindexed learnings.
    """
    migrate()
    reindexed = 0
    try:
        with _conn() as db:
            cols = {r[1] for r in db.execute("PRAGMA table_info(learnings)").fetchall()}
            if "needs_reindex" not in cols:
                return 0
            rows = db.execute(
                "SELECT id, content, type FROM learnings WHERE needs_reindex=1 LIMIT 50"
            ).fetchall()
            if not rows:
                return 0
        from layla.memory.vector_store import add_vector, embed
        for row in rows:
            learning_id = row["id"]
            content = row["content"] or ""
            learning_type = row["type"] or "fact"
            if not content.strip():
                continue
            try:
                vec = embed(content)
                meta = {"content": content, "type": learning_type}
                new_eid = add_vector(vec, meta)
                with _conn() as db:
                    db.execute(
                        "UPDATE learnings SET embedding_id=?, needs_reindex=0 WHERE id=?",
                        (new_eid, int(learning_id)),
                    )
                    db.commit()
                reindexed += 1
            except Exception as _e:
                logger.warning("reindex_failed_learnings: failed for learning %s: %s", learning_id, _e)
    except Exception as _e:
        logger.warning("reindex_failed_learnings: %s", _e)
    if reindexed > 0:
        logger.info("reindex_failed_learnings: successfully reindexed %d learnings", reindexed)
    return reindexed




# ── Fact updates ────────────────────────────────────────────────────────────────────────────────────────
# "<subject> is <value>" with a subject of 3+ words ("The operator's favorite color code is teal-ae0a").
# A newer fact with the same subject and a different value is an UPDATE: the older ones are superseded.
# Live: four contradictory "favorite color code" values accumulated (two learned, one merged by distillation,
# one in the graph) and the model blended them ("teal-c2ad. Earlier, it was teal-7c2c; now it's teal-ae0a").
# Deliberately narrow: 1-2 word subjects ("The user is a developer" / "The user is from Berlin") and
# statements without "is/are" ("I like Python" / "I like Rust") are never treated as updates.
_SUBJECT_IS_VALUE = re.compile(r"^(?P<subj>.+?)\s+(?:is|are)\s+(?P<val>[^.!?]{1,120})[.!?]?$", re.IGNORECASE)


def fact_subject_value(text: str) -> tuple[str, str] | None:
    """(subject, value) of a fact's first sentence when it has the update shape, else None."""
    first = re.split(r"(?<=[.!?])\s+", (text or "").strip(), maxsplit=1)[0].strip()
    first = re.sub(r"\s*\[merged from \d+ similar\]\s*$", "", first)
    m = _SUBJECT_IS_VALUE.match(first)
    if not m:
        return None
    subj = " ".join(m.group("subj").lower().split())
    if len(subj.split()) < 3:
        return None
    return subj, " ".join(m.group("val").lower().split())


def supersede_same_subject(content: str, keep_id: int, *, scan_limit: int = 2000) -> list[int]:
    """Delete older learnings that state the same subject with a different value. Returns removed ids."""
    sv = fact_subject_value(content)
    if not sv:
        return []
    subj, val = sv
    migrate()
    with _conn() as db:
        where = "id != ?"
        if _has_source_col(db):
            where += " AND " + _NOT_INTERNAL_SQL.format(p="")
        rows = db.execute(f"SELECT id, content FROM learnings WHERE {where} ORDER BY id DESC LIMIT ?",
                          (int(keep_id), int(scan_limit))).fetchall()
    stale = []
    for r in rows:
        other = fact_subject_value(_dec(r[1] or ""))
        if other and other[0] == subj and other[1] != val:
            stale.append(int(r[0]))
    if stale:
        delete_learnings_by_id(stale)
        try:
            from layla.memory.memory_graph import remove_nodes

            def _stale_label(label: str) -> bool:
                o = fact_subject_value(label)
                return bool(o and o[0] == subj and o[1] != val)

            remove_nodes(_stale_label)
        except Exception as e:
            logger.debug("supersede: graph cleanup skipped: %s", e)
        logger.info("fact update: superseded %d older value(s) of %r", len(stale), subj[:60])
    return stale
