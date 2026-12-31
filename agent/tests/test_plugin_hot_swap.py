"""Plugins are picked up, changed, switched off and removed while Layla runs, and a tool they add is really callable."""
import os
import shutil
import sys

import pytest
from fastapi.testclient import TestClient

import runtime_safety
from capabilities.registry import CAPABILITIES
from layla.skills.registry import SKILLS
from layla.tools.registry import TOOLS
from services.agent.step_formatting import VALID_TOOLS
from services.skills import plugin_loader


def _plugin(root, name="bench", answer="one", tool="bench_tool"):
    d = root / name
    d.mkdir(exist_ok=True)
    (d / "plugin.yaml").write_text(
        f"name: {name}\nversion: 1.0.0\ntools: [{tool}]\nskills: [{{name: {name}_skill, tools: [read_file]}}]\n"
        f"capabilities: [{{capability: vector_search, id: {name}_impl}}]\n", encoding="utf-8")
    (d / "tools.py").write_text(
        f"def run() -> dict:\n    'Answer {answer}.'\n    return {{'ok': True, 'answer': '{answer}'}}\n"
        f"def register(tools):\n    tools['{tool}'] = {{'fn': run}}\n", encoding="utf-8")
    os.utime(d / "tools.py", (1_700_000_000, 1_700_000_000))  # an edit the .pyc cache cannot see: same size, same second
    return d


@pytest.fixture()
def plugins(tmp_path, monkeypatch):
    import main

    root = tmp_path / "plugins"
    root.mkdir()
    p = tmp_path / "runtime_config.json"
    p.write_text('{"plugins_enabled": true, "plugins_dir": "%s"}' % root.as_posix(), encoding="utf-8")
    monkeypatch.setattr(runtime_safety, "CONFIG_FILE", p)
    runtime_safety.invalidate_config_cache()
    client = TestClient(main.app, client=("127.0.0.1", 5000))
    yield root, client
    plugin_loader._unload()
    plugin_loader._last = None
    runtime_safety.invalidate_config_cache()


def _present():
    return ("bench_tool" in TOOLS, "bench_tool" in VALID_TOOLS, "bench_skill" in SKILLS,
            any(i.id == "bench_impl" for i in CAPABILITIES["vector_search"]))


def test_added_changed_switched_off_and_removed_without_a_restart(plugins, monkeypatch):
    root, client = plugins
    monkeypatch.setattr(sys, "dont_write_bytecode", False)  # as in production: a .pyc is written
    before = set(TOOLS)
    d = _plugin(root)
    assert client.post("/plugins/reload").json()["errors"] == [] and _present() == (True,) * 4
    assert TOOLS["bench_tool"]["fn"]()["answer"] == "one" and TOOLS["bench_tool"]["description"]
    _plugin(root, answer="two")
    client.post("/plugins/reload")
    assert TOOLS["bench_tool"]["fn"]()["answer"] == "two"
    off = client.put("/plugins/bench/enabled", json={"enabled": False}).json()
    assert [(p["id"], p["enabled"]) for p in off["plugins"]] == [("bench", False)] and _present() == (False,) * 4
    client.put("/plugins/bench/enabled", json={"enabled": True})
    assert _present() == (True,) * 4
    shutil.rmtree(d)
    assert client.post("/plugins/reload").json()["plugins"] == [] and _present() == (False,) * 4 and set(TOOLS) == before


def test_a_plugin_cannot_replace_a_built_in_tool(plugins):
    root, client = plugins
    original = TOOLS["write_file"]
    _plugin(root, tool="write_file")
    assert "write_file already exists" in client.post("/plugins/reload").json()["errors"][0]
    assert TOOLS["write_file"] is original


def test_looking_at_plugins_runs_no_plugin_code(plugins):
    root, client = plugins
    d = _plugin(root)
    (d / "tools.py").write_text("from pathlib import Path\np = Path(__file__).with_name('runs')\n"
                                "p.write_text((p.read_text() if p.exists() else '') + 'x')\n", encoding="utf-8")
    client.post("/plugins/reload")
    for url in ("/plugins", "/platform/plugins", "/plugins"):
        assert client.get(url).status_code == 200
    assert (d / "runs").read_text() == "x"


def test_without_consent_no_plugin_code_runs(plugins):
    root, client = plugins
    runtime_safety.save_config_keys({"plugins_enabled": False}, editable_only=False, clamp=False)
    _plugin(root)
    d = client.post("/plugins/reload").json()
    assert d["code_allowed"] is False and "NOT executed" in d["errors"][0]
    assert "bench_tool" not in TOOLS and "bench_skill" in SKILLS


def test_only_the_local_operator_may_reload_or_switch(plugins):
    root, client = plugins
    _plugin(root)
    client.post("/plugins/reload")
    via_tunnel = {"X-Forwarded-For": "203.0.113.9"}
    assert client.post("/plugins/reload", headers=via_tunnel).status_code in (401, 403)
    assert client.put("/plugins/bench/enabled", json={"enabled": False}, headers=via_tunnel).status_code in (401, 403)
    assert _present() == (True,) * 4


def test_bad_requests_are_refused(plugins):
    root, client = plugins
    _plugin(root)
    client.post("/plugins/reload")
    assert client.put("/plugins/nope/enabled", json={"enabled": False}).status_code == 404
    assert client.put("/plugins/bench/enabled", json={"enabled": 0}).status_code == 400
