"""Which learnings rows are Layla's own bookkeeping, not memories about the operator (one owner).

Per-turn agent bookkeeping ("Reflection (<goal>): Worked: ... | outcome_score=0.85") is stored in learnings for
self_improvement's own SQL mining, but it is NOT a memory about the operator. Recalled into prompts it poisoned
answers live: a reply was literally "list_dir succeeded; Task completed | Failed: None | ...". Excluded from recall.
"""
from __future__ import annotations

INTERNAL_LEARNING_SOURCES = ("reflection_engine",)
# ...and by text, for rows that reach recall without their source (the vector index carries content, not source).
INTERNAL_CONTENT_PREFIXES = ("Reflection (",)


def is_internal_learning(item: dict) -> bool:
    """True for Layla's own bookkeeping rows (reflections), however a search result carries them."""
    if not isinstance(item, dict):
        return False
    if str(item.get("source") or "") in INTERNAL_LEARNING_SOURCES:
        return True
    return str(item.get("content") or item.get("text") or "").lstrip().startswith(INTERNAL_CONTENT_PREFIXES)
