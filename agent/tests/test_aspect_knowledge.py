"""A custom aspect with fields of her own becomes an expert: a lane, and a researched knowledge base.

The web and the model are faked; what is checked is which aspect gets the documents, that nothing unsourced is
written, and that deleting the aspect removes only what was generated."""
from __future__ import annotations

import pytest

import orchestrator
import runtime_safety
from layla.memory import knowledge_lexical as kl
from services.personality import aspect_knowledge as ak
from services.personality import custom_aspects as ca
from services.personality import lanes

BODY = ("## Feeding a starter\n- Feed at 1:5:5 starter, flour and water by weight every 12 hours at 24 C [1].\n"
        "- A starter is ready when it doubles within six hours [2].\n\n## Pitfalls\n"
        + "- Cold dough ferments slowly; judge by volume and not by the clock [1].\n" * 4)
SPEC = {"id": "hestia", "name": "Hestia", "base_aspect": "echo", "fields": "sourdough baking, oven care"}


@pytest.fixture()
def kitchen(monkeypatch, tmp_path):
    """Temp knowledge dir, in-memory identity store, fake web and model."""
    import layla.memory.db as db
    import layla.memory.user_profile as up
    import layla.tools.impl.web as web
    import services.llm.llm_gateway as gw

    store: dict[str, str] = {}
    monkeypatch.setattr(db, "get_all_user_identity", lambda: dict(store))
    monkeypatch.setattr(db, "set_user_identity", lambda k, v: store.__setitem__(k, v))
    monkeypatch.setattr(up, "delete_user_identity", lambda k: store.pop(k, None) is not None)
    monkeypatch.setattr(runtime_safety, "knowledge_dir", lambda: tmp_path)
    hits = {"v": [{"href": "https://a.example/x"}, {"href": "https://www.a.example/y"}, {"href": "https://b.example/z"}]}
    monkeypatch.setattr(web, "ddg_search", lambda q, max_results=10: {"ok": True, "results": hits["v"]})
    monkeypatch.setattr(web, "fetch_article", lambda u: {"ok": True, "title": u, "text": "starter " * 200})
    reply = {"v": BODY}
    prompts: list[str] = []
    monkeypatch.setattr(gw, "run_completion", lambda p, **k: (
        prompts.append(p), {"choices": [{"message": {"content": reply["v"]}}]})[1])
    ak._status.clear()
    kl.reset()
    orchestrator.invalidate_aspects_cache()
    yield {"dir": tmp_path, "hits": hits, "reply": reply, "prompts": prompts}
    ak._status.clear()
    kl.reset()
    orchestrator.invalidate_aspects_cache()


def test_creating_an_expert_gives_her_the_lane_and_the_documents(kitchen):
    rec = ca.save_custom_aspect(SPEC)["aspect"]
    assert rec["fields"] == ["sourdough baking", "oven care"]
    st = ak.compile_for("hestia", "Hestia", rec["fields"])
    assert st == {"state": "ready", "docs": ["oven-care.md", "sourdough-baking.md"], "missing": []}
    text = (kitchen["dir"] / "aspects" / "hestia" / "sourdough-baking.md").read_text(encoding="utf-8")
    assert "aspect: hestia" in text and "https://a.example/x" in text and "https://b.example/z" in text
    assert "https://www.a.example/y" not in text  # one page per site
    hit = kl.search("how do I feed a sourdough starter", aspect_ids=["hestia"])[0]
    assert hit["source"].startswith("aspects/hestia/")
    assert lanes.owner("my sourdough baking went flat", orchestrator._load_aspects())["id"] == "hestia"


@pytest.mark.parametrize("bad", ["", "I could not reach the model server.", BODY.replace("[1]", "").replace("[2]", ""),
                                 BODY.replace("[2]", "[9]")])
def test_a_reply_that_does_not_cite_the_pages_is_not_stored(kitchen, bad):
    ca.save_custom_aspect(SPEC)
    kitchen["reply"]["v"] = bad
    st = ak.compile_for("hestia", "Hestia", ["sourdough baking"])
    assert st["state"] == "failed" and st["missing"] == ["sourdough baking"]
    assert not (kitchen["dir"] / "aspects" / "hestia").exists()


def test_without_sources_the_model_is_not_asked(kitchen):
    ca.save_custom_aspect(SPEC)
    kitchen["hits"]["v"] = []
    assert ak.compile_for("hestia", "Hestia", ["sourdough baking"])["state"] == "failed"
    assert kitchen["prompts"] == []


def test_a_failed_rebuild_keeps_the_old_base_and_delete_keeps_the_operators_files(kitchen):
    ca.save_custom_aspect(SPEC)
    ak.compile_for("hestia", "Hestia", ["sourdough baking"])
    d = kitchen["dir"] / "aspects" / "hestia"
    kitchen["hits"]["v"] = []
    ak.compile_for("hestia", "Hestia", ["sourdough baking"])
    assert (d / "sourdough-baking.md").is_file()
    (d / "my-own-notes.md").write_text("mine", encoding="utf-8")
    assert ca.delete_custom_aspect("hestia") is True
    assert [f.name for f in d.iterdir()] == ["my-own-notes.md"]


def test_an_aspect_deleted_during_research_leaves_nothing_behind(kitchen, monkeypatch):
    ca.save_custom_aspect(SPEC)
    monkeypatch.setattr(ak, "_write_up", lambda f, s: (ca.delete_custom_aspect("hestia"), BODY)[1])
    assert ak.compile_for("hestia", "Hestia", ["sourdough baking"])["state"] == "none"
    assert not (kitchen["dir"] / "aspects" / "hestia").exists()


@pytest.mark.parametrize("bad", ["../x", "a/b", "", "C:evil"])
def test_the_id_cannot_leave_the_aspects_folder(kitchen, bad):
    with pytest.raises(ValueError):
        ak.aspect_dir(bad)


def test_a_custom_aspect_without_fields_does_not_compete_for_her_parents(kitchen):
    """She copied the parent's lane, so both scored the same and the question went to neither."""
    ca.save_custom_aspect({"id": "smith", "name": "Smith", "base_aspect": "brigid"})
    roster = orchestrator._load_aspects()
    assert any(a["id"] == "smith" for a in roster)
    assert lanes.owner("What feeds and speeds for a 6 mm end mill in aluminium?", roster)["id"] == "brigid"


def test_the_route_starts_research_and_the_switch_stops_it(kitchen, monkeypatch):
    from fastapi.testclient import TestClient

    from main import app

    started: list[tuple] = []
    real = ak.start
    monkeypatch.setattr(ak, "start", lambda *a: started.append(a))
    c = TestClient(app)
    assert c.post("/character/custom-aspects", json=SPEC).json()["ok"] is True
    assert started == [("hestia", "Hestia", ["sourdough baking", "oven care"])]
    assert c.get("/character/custom-aspects").json()["custom"][0]["knowledge"] == {"state": "none"}
    assert c.post("/character/custom-aspects/hestia/knowledge").json()["ok"] is True and len(started) == 2
    assert c.post("/character/custom-aspects/nobody/knowledge").status_code == 404
    cfg = runtime_safety.load_config()
    monkeypatch.setattr(runtime_safety, "load_config", lambda: {**cfg, "aspect_knowledge_research_enabled": False})
    assert real("hestia", "Hestia", ["sourdough baking"]) is None and ak.status("hestia") == {"state": "none"}
