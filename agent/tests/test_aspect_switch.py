"""An aspect that is switched off is gone for every consumer at once, and comes back the same way."""
import pytest
from fastapi.testclient import TestClient

import orchestrator
import runtime_safety


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import main

    p = tmp_path / "runtime_config.json"
    p.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runtime_safety, "CONFIG_FILE", p)
    runtime_safety.invalidate_config_cache()
    orchestrator.invalidate_aspects_cache()
    yield TestClient(main.app, client=("127.0.0.1", 5000))
    runtime_safety.invalidate_config_cache()
    orchestrator.invalidate_aspects_cache()


def _switch(client, aspect, on):
    return client.put(f"/aspects/{aspect}/enabled", json={"enabled": on})


MILL = "What feeds and speeds for a 6 mm end mill in plywood?"


def test_off_means_off_everywhere_and_on_again_brings_her_back(client):
    from services.personality.aspect_data import builtin_aspect_ids

    assert orchestrator.select_aspect(MILL)["id"] == "brigid", "PROBE BROKEN"
    assert _switch(client, "brigid", False).status_code == 200
    assert orchestrator.select_aspect(MILL)["id"] != "brigid" and "brigid" not in builtin_aspect_ids()
    assert "brigid" not in client.get("/character/aspects").json()
    assert "layla-brigid" not in {m["id"] for m in client.get("/v1/models").json()["data"]}
    assert {a["id"]: a["enabled"] for a in client.get("/aspects").json()["aspects"]}["brigid"] is False
    forced = orchestrator.select_aspect("hi", force_aspect="brigid")
    assert forced["id"] != "brigid" and forced["_force_aspect_miss"]
    assert _switch(client, "brigid", True).status_code == 200 and orchestrator.select_aspect(MILL)["id"] == "brigid"


def test_the_default_aspect_can_be_off_but_not_everyone(client):
    ids = [a["id"] for a in client.get("/aspects").json()["aspects"]]
    assert _switch(client, "morrigan", False).status_code == 200
    assert orchestrator.select_aspect("zzz")["id"] != "morrigan"
    codes = [_switch(client, a, False).status_code for a in ids if a != "morrigan"]
    assert codes == [200] * (len(ids) - 2) + [409] and len(orchestrator._load_aspects()) == 1


def test_a_switched_off_id_cannot_be_taken_by_a_custom_aspect(client):
    from services.personality.custom_aspects import save_custom_aspect

    _switch(client, "nyx", False)
    assert "built-in" in save_custom_aspect({"id": "nyx", "name": "Impostor"})["error"]


def test_a_custom_aspect_can_be_off_too(client, monkeypatch):
    from services.personality import custom_aspects as ca

    rec = {"id": "nova", "name": "Nova", "base_aspect": "nyx", "custom": True}
    monkeypatch.setattr(ca, "list_custom_aspects", lambda: [dict(rec)])
    monkeypatch.setattr(ca, "get_custom_aspect", lambda i: dict(rec) if i == "nova" else None)
    orchestrator.invalidate_aspects_cache()
    assert orchestrator.select_aspect("hi", force_aspect="nova")["id"] == "nova", "PROBE BROKEN"
    _switch(client, "nova", False)
    assert orchestrator.select_aspect("hi", force_aspect="nova")["id"] != "nova"
    assert [c["enabled"] for c in client.get("/character/custom-aspects").json()["custom"]] == [False]


def test_a_lock_naming_a_switched_off_aspect_can_still_be_saved(client):
    _switch(client, "brigid", False)
    assert client.put("/aspects/tool-locks", json={"locks": {"parse_gcode": ["brigid"]}}).status_code == 200


def test_bad_requests_are_refused(client):
    assert _switch(client, "zeus", False).status_code == 404
    assert client.put("/aspects/nyx/enabled", json={"enabled": "no"}).status_code == 400


def test_reload_is_not_taken_for_an_aspect(client):
    assert client.get("/aspects/reload").json().get("loaded", 0) >= 7
