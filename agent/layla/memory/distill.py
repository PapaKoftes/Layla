"""
Lightweight memory distillation: detect similar learnings/outcomes,
merge into summarized experience, prevent memory bloat.
Run periodically after outcome memory write.
"""
import logging
import re
import unicodedata

logger = logging.getLogger("layla")

# Similarity threshold: word-set overlap ratio (0 = none, 1 = identical)
_DISTILL_SIMILARITY_THRESHOLD = 0.55
_STOP_WORDS = frozenset({
    "the", "a", "an", "in", "is", "of", "to", "and", "or", "for", "on", "at", "it", "as", "by",
})


def score_learning_content(content: str) -> float:
    """Heuristic 0..1 for optional quality gate (length, token count, junk patterns)."""
    if not content or not isinstance(content, str):
        return 0.0
    c = content.strip()
    if len(c) < 12:
        return 0.2
    if len(c) > 800:
        score = 0.85
    elif len(c) > 80:
        score = 0.7
    else:
        score = 0.45
    low = c.lower()
    junk = ("i don't know", "as an ai", "cannot assist", "sorry,")
    if any(j in low for j in junk):
        score *= 0.5
    words = len(c.split())
    if words < 4:
        score *= 0.7
    return min(1.0, max(0.0, score))


# Structural junk that is never knowledge, regardless of score: stored run objectives,
# research answer-templates echoed verbatim, and leaked control markers. These polluted
# the learnings table and hijacked unrelated turns when injected as "Things I remember".
_LEARNING_REJECT_RE = re.compile(
    r"^\s*Objective:\s"                                        # stored run objective echo
    r"|Provide:\s*a concise overview,\s*key concepts"          # research answer template
    r"|Cite sources where possible"
    r"|\[(?:EARNED_TITLE|Active aspect|REFUSED|TOOL|SYSTEM)\b"  # leaked control markers
    # ── Prompt-context block headers ──
    # The assembled prompt injects these blocks; a weak local model regurgitates them into its reply,
    # and the extractor stored them as knowledge. That CLOSES A FEEDBACK LOOP: the block becomes a
    # learning, the learning is re-injected into the next prompt as "Things I remember", the model
    # echoes it again, and its tokens spawn new knowledge-graph nodes. Observed live — graph nodes
    # 'ValueError' / 'Hello.' / 'TEXT' / 'talking' were harvested from bleed rows. Anchored: a real
    # learning never OPENS with a block header, so this cannot eat legitimate knowledge.
    r"|^\s*Knowledge graph associations:"
    r"|^\s*Things I remember:"
    r"|^\s*Relevant memories:"
    r"|^\s*(?:Recent learnings|Conversation summaries):"
    # ── Verbatim system-prompt / persona-contract prose ──
    # Mirrors _SYSTEM_PROMPT_BLEED_RE in services/agent/response_builder.py. Duplicated deliberately:
    # this is the memory layer's own floor and must not import an agent service to enforce it. The
    # real fix is upstream (run_finalizer sanitizes before extracting); this is the backstop for the
    # ~10 other writers (distill, tools, jobs, ingestion) that never touch the router.
    r"|This is a written TEXT chat"
    r"|never mention audio, voice"
    r"|Reply with ONLY your message to the user"
    r"|private stage direction"
    r"|No theatrical or roleplay opening"
    r"|Do not output labels or repeat instructions"
    r"|^\s*\*\*(?:Core|Voice Contract|Boundaries|Style|Prime Directive)\*\*:",
    re.IGNORECASE,
)


def is_memory_junk(content: str) -> bool:
    """Structural check shared by every durable-memory write primitive.

    True when content is a run-log echo ('Objective: …', 'User: … replied: …'), a research
    answer-template, or carries a leaked control marker — none of which is knowledge and all
    of which hijack the prompt when later injected. Cheap regex; no config, no scoring.
    """
    return bool(content and _LEARNING_REJECT_RE.search(content))


def passes_learning_quality_gate(content: str) -> tuple[bool, float]:
    """When learning_quality_gate_enabled, reject low-score content before DB insert."""
    # Hard structural reject (applies even if the gate is disabled): run-log echoes and
    # leaked markers are noise, not knowledge, and must never enter the learnings table.
    if content and _LEARNING_REJECT_RE.search(content):
        return False, 0.0
    try:
        import runtime_safety

        cfg = runtime_safety.load_config()
        # Default True to match config_schema + DEFAULTS (advertised default). A False
        # fallback here silently disabled the gate whenever load_config was bypassed or
        # returned a partial cfg — contradicting the documented contract.
        if not cfg.get("learning_quality_gate_enabled", True):
            return True, 1.0
        min_s = float(cfg.get("learning_quality_min_score", 0.35))
    except Exception:
        return True, 1.0
    s = score_learning_content(content)
    return s >= min_s, s
_MAX_DISTILLED_CONTENT = 400


def _normalize_for_similarity(text: str) -> set:
    """Lowercase words in any script. Marks count as letters: Hindi and Thai words fall apart without them."""
    if not text or not isinstance(text, str):
        return set()
    folded = unicodedata.normalize("NFKC", text).lower()
    cleaned = "".join(ch if unicodedata.category(ch)[0] in "LMN" else " " for ch in folded)
    return set(w for w in cleaned.split() if len(w) > 2 and w not in _STOP_WORDS)


def _similarity(a: set, b: set) -> float:
    """Jaccard-like: |intersection| / |union|."""
    # No words to compare is not a match: it once made any two Russian memories identical, and merged them.
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _group_similar(learnings: list[dict]) -> list[list[dict]]:
    """Group learnings by content similarity. Each group has 2+ items to merge."""
    if len(learnings) < 2:
        return []
    # Precompute normalized sets
    items = []
    for L in learnings:
        c = (L.get("content") or "").strip()
        items.append({"dict": L, "content": c, "words": _normalize_for_similarity(c)})
    used = set()
    groups = []
    for i, x in enumerate(items):
        if i in used:
            continue
        group = [x["dict"]]
        used.add(i)
        for j, y in enumerate(items):
            if j <= i or j in used:
                continue
            if _similarity(x["words"], y["words"]) >= _DISTILL_SIMILARITY_THRESHOLD:
                group.append(y["dict"])
                used.add(j)
        if len(group) >= 2:
            groups.append(group)
    return groups


def _first_sentence(c: str) -> str:
    # First sentence (boundary = . ! ? followed by whitespace), not the first '.' — the old split('.')[0]
    # cut mid-string on decimals ('3.14'), abbreviations ('e.g.'), and URLs.
    return re.split(r"(?<=[.!?])\s+", c, maxsplit=1)[0][:120]


def _same_statement_new_value(newer: str, older: str) -> bool:
    """Same sentence with one or two words changed: "favorite color code is teal-d2c3" -> "... teal-ebab"."""
    a, b = newer.lower().split(), older.lower().split()
    changed = sum(x != y for x, y in zip(a, b))
    # Most of the sentence must be the same: Chinese and Japanese have no spaces, so a whole sentence is one word.
    return len(a) == len(b) and 0 < changed <= 2 and changed * 2 <= len(a)


def _summarize_group(group: list[dict]) -> str:
    """One short summary for a group of similar learnings — NEWEST first.

    Merging used to keep input order (oldest first): "my favorite color code is teal-d2c3" then the update
    "... teal-ebab" became "...teal-d2c3. ...teal-ebab." and, live, Layla answered with the OLD value. A
    later merge keeps only each row's first sentence and at most three parts, so the newest value could
    then be dropped entirely. Now the newest statement leads (and so survives every later merge), and an
    older statement of the same fact with a different value is dropped.
    """
    ordered = sorted(group, key=lambda L: (str(L.get("created_at") or ""), L.get("id") or 0), reverse=True)
    parts: list[str] = []
    for L in ordered:
        c = (L.get("content") or "").strip()
        if not c:
            continue
        first = _first_sentence(c)
        if not first or first in parts:
            continue
        # An older statement of the same fact with a different value is DROPPED. It used to be kept as
        # "Earlier: ...", but live the model still answered with the labelled old value.
        if any(_same_statement_new_value(p, first) for p in parts):
            continue
        parts.append(first)
    if not parts:
        return "Merged experience (no content)."
    summary = " ".join(parts[:3])
    if len(summary) > _MAX_DISTILLED_CONTENT:
        summary = summary[:_MAX_DISTILLED_CONTENT - 3] + "..."
    if len(group) > 1:
        summary += f" [merged from {len(group)} similar]"
    return summary


def _drop_vectors(ids: list) -> None:
    ids = [e for e in ids if e]
    if not ids:
        return
    try:
        from layla.memory.vector_store import delete_vectors_by_ids

        delete_vectors_by_ids(ids)
    except Exception as e:
        logger.debug("distill vector delete failed: %s", e)


def _merge_groups(groups: list[list[dict]]) -> dict:
    """Merge pre-computed groups into distilled learnings. Returns {merged_groups, removed, added}."""
    from layla.memory.db import delete_learnings_by_id
    from services.memory.memory_router import save_learning  # canonical write path

    if not groups:
        return {"merged_groups": 0, "removed": 0, "added": 0}
    removed = 0
    added = 0
    for group in groups:
        ids_to_remove = [L["id"] for L in group if L.get("id")]
        # Collect old embedding IDs so we can remove them from ChromaDB
        old_embedding_ids = [L["embedding_id"] for L in group if L.get("embedding_id")]
        summary = _summarize_group(group)
        try:
            embedding_id = ""
            try:
                from layla.memory.vector_store import add_vector, embed
                vec = embed(summary)
                embedding_id = add_vector(vec, {"content": summary, "type": "distilled"})
            except Exception as ve:
                logger.debug("distill vector update failed: %s", ve)
            # Save BEFORE deleting: the save can be refused (rate limit, quality gate), and the originals were
            # already gone by then.
            new_id = save_learning(content=summary, kind="distilled", embedding_id=embedding_id)
            saved = isinstance(new_id, int) and new_id > 0
            if not saved or new_id in ids_to_remove:
                _drop_vectors([embedding_id])  # nothing new was stored, so nothing uses it
            if not saved:
                logger.debug("distill: merged memory was not saved, keeping the %d originals", len(group))
                continue
            kept = [L.get("embedding_id") for L in group if L.get("id") == new_id]
            ids_to_remove = [i for i in ids_to_remove if i != new_id]
            delete_learnings_by_id(ids_to_remove)
            removed += len(ids_to_remove)
            _drop_vectors([e for e in old_embedding_ids if e not in kept])
            added += 1
        except Exception as e:
            logger.debug("distill merge failed: %s", e)
    return {"merged_groups": len(groups), "removed": removed, "added": added}


def memory_distill(learnings: list[dict]) -> dict:
    """
    Detect similar learnings, merge into summarized experience, update DB.
    learnings: list of dicts with keys id, content, type, created_at (e.g. get_recent_learnings).
    Returns: {"merged_groups": N, "removed": M, "added": K}.
    """
    # Never merge Layla's own bookkeeping: a merged row loses its source and then passes as a fact.
    learnings = [L for L in (learnings or []) if not (L.get("content") or "").lstrip().startswith("Reflection (")]
    if len(learnings) < 2:
        return {"merged_groups": 0, "removed": 0, "added": 0}
    groups = _group_similar(learnings)
    return _merge_groups(groups)


def memory_distill_semantic(learnings: list[dict], threshold: float = 0.75) -> dict:
    """
    Optional: cluster learnings by sentence embedding similarity, then merge.
    Falls back to memory_distill (Jaccard) if embeddings unavailable.
    """
    if not learnings or len(learnings) < 2:
        return {"merged_groups": 0, "removed": 0, "added": 0}
    try:
        import numpy as np

        from layla.memory.vector_store import embed
        valid = [(i, L) for i, L in enumerate(learnings) if (L.get("content") or "").strip()
                 and not (L.get("content") or "").lstrip().startswith("Reflection (")]
        if len(valid) < 2:
            return memory_distill(learnings)
        subset = [v[1] for v in valid]
        vecs = [embed((L.get("content") or "").strip()[:500]) for L in subset]
        if len(vecs) < 2:
            return memory_distill(learnings)
        try:
            from sklearn.cluster import AgglomerativeClustering
            X = np.array(vecs, dtype=np.float32)
            n_clusters = max(1, min(len(vecs) - 1, len(vecs) // 2))
            clustering = AgglomerativeClustering(n_clusters=n_clusters, metric="cosine", linkage="average")
            labels = clustering.fit_predict(X)
            groups = []
            for lid in set(labels):
                idxs = [i for i, lbl in enumerate(labels) if lbl == lid]
                if len(idxs) >= 2:
                    groups.append([subset[i] for i in idxs])
            if not groups:
                return memory_distill(learnings)
            return _merge_groups(groups)
        except ImportError:
            return memory_distill(learnings)
    except Exception:
        return memory_distill(learnings)


def distill_rules(learnings: list[dict], max_rules: int = 5) -> list[str]:
    """
    Generate distilled rules from learnings clusters.
    Returns list of rule strings like "Prefer X when Y".
    """
    if not learnings or len(learnings) < 2:
        return []
    groups = _group_similar(learnings)
    rules = []
    for group in groups[:max_rules]:
        summary = _summarize_group(group)
        if summary and "Merged" not in summary:
            rule = f"When: {summary[:150]}"
            if len(summary) > 150:
                rule += "..."
            rules.append(rule)
    return rules[:max_rules]


def run_distill_after_outcome(n: int = 50, use_semantic: bool = False) -> dict:
    """
    Call after outcome memory write: load recent learnings and run distillation.
    use_semantic: if True, try embedding-based clustering (requires sentence-transformers).
    Returns result of memory_distill (or zeros if skipped).
    """
    from layla.memory.db import get_recent_learnings

    learnings = get_recent_learnings(n=n)
    if use_semantic:
        return memory_distill_semantic(learnings)
    return memory_distill(learnings)
