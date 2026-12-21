"""HyDE retrieval (search_with_hyde) was shipped but untested. Verify it uses the
hypothetical-document path (generate → embed → fuse) and falls back to dense search when
the LLM is unavailable."""
from __future__ import annotations

import layla.memory.vector_store as vs


class _Coll:
    def __init__(self, n):
        self.n = n

    def count(self):
        return self.n


def test_hyde_uses_hypothetical_and_fuses(monkeypatch):
    monkeypatch.setattr(vs, "_get_chroma_collection", lambda: _Coll(5))
    monkeypatch.setattr(vs, "_vector_enabled", lambda: True)
    monkeypatch.setattr(
        "services.llm.llm_gateway.run_completion",
        lambda *a, **k: {"choices": [{"message": {"content": "A sufficiently long hypothetical factual answer about the topic."}}]},
        raising=False,
    )
    monkeypatch.setattr(vs, "embed", lambda t: [0.1] * 8, raising=False)
    calls = {"n": 0}

    def _search(vec, k=5):
        calls["n"] += 1
        return [{"content": f"doc{calls['n']}", "id": calls["n"], "score": 0.9}]

    monkeypatch.setattr(vs, "search_similar", _search, raising=False)
    monkeypatch.setattr(vs, "_reciprocal_rank_fusion", lambda lists, k: lists[0][:k], raising=False)

    res = vs.search_with_hyde("what is X?", k=3)
    assert res                      # got results via the HyDE path
    assert calls["n"] >= 2          # searched with BOTH the hypothetical vector and the original query (fusion)


def test_hyde_falls_back_when_llm_unavailable(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("no llm")

    monkeypatch.setattr("services.llm.llm_gateway.run_completion", _boom, raising=False)
    monkeypatch.setattr(vs, "embed", lambda t: [0.1] * 8, raising=False)
    monkeypatch.setattr(vs, "search_similar", lambda vec, k=5: [{"content": "fallback", "id": 1}], raising=False)

    assert vs.search_with_hyde("q", k=3, fallback=True) == [{"content": "fallback", "id": 1}]
    assert vs.search_with_hyde("q", k=3, fallback=False) == []


def test_hyde_makes_no_model_call_for_an_empty_store(monkeypatch):
    """Live: a fresh install paid an extra 120-token model call per turn to search a store with no rows."""
    calls = []
    monkeypatch.setattr("services.llm.llm_gateway.run_completion", lambda *a, **k: calls.append(1) or {}, raising=False)
    monkeypatch.setattr(vs, "_get_chroma_collection", lambda: _Coll(0))
    monkeypatch.setattr(vs, "_vector_enabled", lambda: True)
    monkeypatch.setattr(vs, "embed", lambda t: [0.1] * 8, raising=False)
    monkeypatch.setattr(vs, "search_similar", lambda vec, k=5: [], raising=False)
    assert vs.search_with_hyde("what is X?", k=3) == []
    assert not calls, "HyDE generated a hypothetical answer for an empty store"


def test_hyde_asks_about_the_operators_words_not_the_workspace_line(monkeypatch):
    seen = []
    monkeypatch.setattr("services.llm.llm_gateway.run_completion",
                        lambda p, **k: seen.append(p) or {"choices": [{"message": {"content": "x" * 40}}]}, raising=False)
    monkeypatch.setattr(vs, "_get_chroma_collection", lambda: _Coll(3))
    monkeypatch.setattr(vs, "_vector_enabled", lambda: True)
    monkeypatch.setattr(vs, "embed", lambda t: [0.1] * 8, raising=False)
    monkeypatch.setattr(vs, "search_similar", lambda vec, k=5: [], raising=False)
    vs.search_with_hyde("[Active workspace: C:\\ws]\nWhat is my favorite color?", k=3)
    assert seen and "Active workspace" not in seen[0] and "favorite color" in seen[0], seen
