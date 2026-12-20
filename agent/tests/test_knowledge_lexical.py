"""The knowledge library must answer the question asked, without an embedder.

With use_chroma off, every turn used to be grounded in the first 4 KB of "API design patterns"."""
from __future__ import annotations

import pytest

from layla.memory import knowledge_lexical as kl
from services.prompts.system_head_builder import _resolve_knowledge_block

CFG = {"use_chroma": False, "knowledge_chunks_k": 5, "knowledge_max_bytes": 4000}


@pytest.fixture(autouse=True)
def _fresh_index():
    kl.reset()
    yield
    kl.reset()


@pytest.mark.parametrize(("q", "aid", "doc"), [
    ("What feeds and speeds for a 6 mm end mill in aluminium?", "brigid", "packs/fabrication/feeds-and-speeds.md"),
    ("My stepper motor skips steps under load", "brigid", "packs/embedded/"),
    ("what is confirmation bias", "cassandra", "bias"),
    ("what chord progression sounds sad", "eris", "eris-music"),
    ("how do I rebase a git branch", "morrigan", "git-workflow"),
])
def test_the_head_gets_docs_about_the_question(q, aid, doc):
    state: dict = {}
    block = _resolve_knowledge_block(CFG, q, {"id": aid}, state, False)
    assert block and doc in state["cited_knowledge_sources"][0], state
    assert "API design patterns" not in block


@pytest.mark.parametrize("q", ["what's the capital of France", "write a poem about rain", "remember that my cat is called Miso"])
def test_nothing_on_topic_means_no_reference_block(q):
    assert _resolve_knowledge_block(CFG, q, {"id": "morrigan"}, {}, False) == ""


def test_the_speaking_aspects_docs_are_preferred(tmp_path, monkeypatch):
    import runtime_safety

    for aid in ("nyx", "lilith"):
        (tmp_path / f"{aid}.md").write_text(f"---\naspect: {aid}\n---\n# Consent\n\nconsent forms in studies", encoding="utf-8")
    monkeypatch.setattr(runtime_safety, "knowledge_dir", lambda: tmp_path)
    kl.reset()
    for aid in ("nyx", "lilith"):
        assert kl.search("consent forms", aspect_ids=[aid])[0]["source"] == f"{aid}.md"


def test_a_changed_library_is_picked_up_and_a_disabled_pack_is_not_read(tmp_path, monkeypatch):
    import runtime_safety

    monkeypatch.setattr(runtime_safety, "knowledge_dir", lambda: tmp_path)
    monkeypatch.setattr(kl, "_RECHECK_SECONDS", 0.0)
    kl.reset()
    assert kl.search("sourdough starter") == []
    d = tmp_path / "packs" / "baking"
    d.mkdir(parents=True)
    (d / "bread.md").write_text("# Bread\n\nfeed the sourdough starter daily", encoding="utf-8")
    assert kl.search("sourdough starter")[0]["source"] == "packs/baking/bread.md"
    monkeypatch.setattr(runtime_safety, "load_config", lambda: {"knowledge_packs": ["core"]})
    assert kl.search("sourdough starter") == []


def test_the_knowledge_tool_works_without_vectors(monkeypatch):
    from layla.memory import vector_store as vs
    from layla.tools.impl.memory import vector_search

    monkeypatch.setattr(vs, "get_knowledge_chunks_with_sources", lambda *a, **k: [])
    r = vector_search("climb milling versus conventional milling")
    assert r["ok"] and any("fabrication" in x["source"] for x in r["results"])
