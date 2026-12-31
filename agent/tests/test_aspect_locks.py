"""Aspect locks hold wherever a tool can be offered or run, and change nothing until one is set."""
import inspect

import pytest
from fastapi.testclient import TestClient

import runtime_safety
from layla.tools.registry import TOOLS
from services.tools.aspect_locks import lock_refusal, locked_tools

LOCK = {"aspect_tool_locks": {"generate_gcode": ["brigid"]}}


def test_no_locks_by_default():
    import json

    assert json.load(open("runtime_config.example.json", encoding="utf-8-sig"))["aspect_tool_locks"] == {}
    assert locked_tools("morrigan", TOOLS, {}) == {} and lock_refusal("generate_gcode", {"aspect": "morrigan"}, {}) is None


@pytest.mark.parametrize("token, covered", [("generate_gcode", "generate_gcode"), ("git_*", "git_push"),
                                            ("group:runtime", "shell"), ("feature:vision", "analyze_image")])
def test_every_kind_of_key_locks_its_tools(token, covered):
    cfg = {"aspect_tool_locks": {token: "Brigid"}}
    assert locked_tools("morrigan", TOOLS, cfg)[covered] == ["brigid"]
    assert locked_tools("brigid", TOOLS, cfg) == {}
    assert "read_file" not in locked_tools("morrigan", TOOLS, cfg)


def test_a_tool_under_two_locks_needs_an_aspect_on_both():
    cfg = {"aspect_tool_locks": {"shell": ["morrigan", "brigid"], "group:runtime": ["brigid"]}}
    assert "shell" in locked_tools("morrigan", TOOLS, cfg) and "shell" not in locked_tools("brigid", TOOLS, cfg)


def _offered(monkeypatch, aspect, goal="Generate G-code for part.dxf with generate_gcode", **cfg):
    import agent_loop

    base = runtime_safety.load_config()
    monkeypatch.setattr(runtime_safety, "load_config", lambda: {**base, **LOCK, **cfg})
    return agent_loop._get_tools_for_goal(goal, state={"original_goal": goal, "aspect": aspect})


def test_only_the_owner_is_offered_the_tool(monkeypatch):
    lock = {"aspect_tool_locks": {"parse_gcode": ["brigid"]}}
    assert "parse_gcode" in _offered(monkeypatch, "brigid", **lock), "PROBE BROKEN: never offered"
    assert "parse_gcode" not in _offered(monkeypatch, "morrigan", **lock)


def test_the_lock_holds_when_routing_fails_and_everything_is_offered(monkeypatch):
    import services.tools.intent_router as ir

    def broken(*a, **k):
        raise RuntimeError

    monkeypatch.setattr(ir, "route_intent", broken)
    got = _offered(monkeypatch, "morrigan")
    assert len(got) > 100, "PROBE BROKEN: not the fallback"
    assert "generate_gcode" not in got


def test_a_batched_tool_is_refused_and_nothing_in_the_batch_runs(monkeypatch):
    import core.executor
    from services.agent import decision_loop as dl

    ran = []
    monkeypatch.setattr(core.executor, "run_tool", lambda *a, **k: ran.append(a) or {"ok": True})
    state = {"aspect": "morrigan", "steps": [], "original_goal": "x", "tool_calls": 0}
    args = {"state": state, "intent": "read_file", "decision": {"args": {}}, "cfg": dict(LOCK), "workspace": "",
            "_extra_batch": [{"tool": "generate_gcode", "args": {}}], "allow_run": True, "allow_write": True,
            "ux_state_queue": None, "_VALID_TOOLS": frozenset(TOOLS)}
    assert set(args) == set(inspect.signature(dl._run_concurrent_batch).parameters)
    assert dl._run_concurrent_batch(**args) == "continue"
    assert state["steps"][-1]["result"]["reason"] == "aspect_locked" and ran == []


def test_the_guard_says_whose_tool_it_is(monkeypatch):
    from services.agent.tool_guards import run_tool_guards

    state = {"aspect": "morrigan", "steps": [], "original_goal": "x"}
    blocked, _ = run_tool_guards("generate_gcode", {"args": {}}, state, dict(LOCK), "x", "", "",
                                 get_tools_for_goal_fn=lambda *a, **k: frozenset({"reason"}),
                                 log_tool_outcome_fn=lambda *a: None, format_steps_fn=lambda s: "",
                                 valid_tools=frozenset(TOOLS))
    assert blocked and "reserved for brigid" in state["steps"][-1]["result"]["message"]


def test_a_locked_tool_cannot_be_reached_by_scheduling_it():
    from services.agent.tool_guards import run_tool_guards

    def guard(aspect):
        state = {"aspect": aspect, "steps": [], "original_goal": "x"}
        run_tool_guards("schedule_task", {"args": {"tool_name": "parse_gcode"}}, state,
                        {"aspect_tool_locks": {"parse_gcode": ["brigid"]}}, "x", "", "",
                        get_tools_for_goal_fn=lambda *a, **k: frozenset({"schedule_task"}),
                        log_tool_outcome_fn=lambda *a: None, format_steps_fn=lambda s: "", valid_tools=frozenset(TOOLS))
        return [s["result"].get("reason") for s in state["steps"]]

    assert guard("morrigan") == ["aspect_locked"] and "aspect_locked" not in guard("brigid")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import main

    p = tmp_path / "runtime_config.json"
    p.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runtime_safety, "CONFIG_FILE", p)
    runtime_safety.invalidate_config_cache()
    yield TestClient(main.app, client=("127.0.0.1", 5000))
    runtime_safety.invalidate_config_cache()


def test_locks_are_set_and_read_over_the_api(client):
    r = client.put("/aspects/tool-locks", json={"locks": {"generate_gcode": ["Brigid"], "group:web": ["nyx", "eris"]}})
    assert r.status_code == 200, r.text
    got = client.get("/aspects/tool-locks").json()
    assert got["locks"] == {"generate_gcode": ["brigid"], "group:web": ["nyx", "eris"]}
    assert runtime_safety.load_config()["aspect_tool_locks"] == got["locks"] and got["tools"]["generate_gcode"] == 1


def test_only_the_local_operator_may_change_locks_or_switched_off_tools(client):
    """With remote access on, a remote caller holding a valid token could switch a denied tool back on."""
    before = {"locks": {"generate_gcode": ["brigid"]}, "off": ["shell"]}
    assert client.put("/aspects/tool-locks", json=before).status_code == 200
    r = client.put("/aspects/tool-locks", json={"locks": {}, "off": []}, headers={"X-Forwarded-For": "203.0.113.9"})
    assert r.status_code == 403 and "local-only" in r.json()["error"]
    got = client.get("/aspects/tool-locks").json()
    assert (got["locks"], got["off"]) == (before["locks"], before["off"])


def test_everything_the_screen_offers_can_be_reserved(client):
    got = client.get("/aspects/tool-locks").json()
    assert {"group:web", "feature:vision", "shell"} <= set(got["choices"])
    assert {"morrigan", "brigid"} <= {a["id"] for a in got["aspects"]}
    r = client.put("/aspects/tool-locks", json={"locks": {c: ["brigid"] for c in got["choices"]}})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("locks, why", [({"no_such_tool": ["brigid"]}, "no_such_tool"), ({"shell": ["zeus"]}, "zeus"),
                                        ({"shell": []}, "shell"), ("x", "locks")])
def test_a_lock_that_would_do_nothing_or_lock_everyone_out_is_rejected(client, locks, why):
    r = client.put("/aspects/tool-locks", json={"locks": locks})
    assert r.status_code == 400 and why in r.json()["error"]
    assert client.get("/aspects/tool-locks").json()["locks"] == {}


@pytest.mark.parametrize("goal", ["Use read_file to open stats.py and tell me what it does", "fix the failing tests",
                                  "what does the error in main.py mean"])
def test_a_switched_off_tool_is_never_offered_again(monkeypatch, goal):
    """Live: routing added the basic tools back after the policy had removed them, and the file was read."""
    assert "read_file" in _offered(monkeypatch, "morrigan", goal), "PROBE BROKEN: never offered"
    got = _offered(monkeypatch, "morrigan", goal, tools_deny=["read_file"])
    assert got and "read_file" not in got
    off = _offered(monkeypatch, "morrigan", goal, remote_model_name="qwen4",
                   tools_by_provider={"qwen4": {"tools_deny": ["read_file"]}})
    assert "read_file" not in off


def test_everything_can_be_switched_off(monkeypatch):
    assert _offered(monkeypatch, "morrigan", "fix the failing tests", tools_deny=["*"]) <= {"reason"}


@pytest.mark.parametrize("cfg, reason, says", [
    ({"tools_deny": ["list_dir"]}, "tool_off", "switched off"),
    ({"aspect_tool_locks": {"list_dir": ["nyx"]}}, "aspect_locked", "reserved for nyx")])
def test_naming_a_tool_she_may_not_use_gets_the_reason(monkeypatch, tmp_path, cfg, reason, says):
    """Live: the tool was silently left out of the offer and the reply was "Ready. What do you need?"."""
    import agent_loop
    from services.agent.turn import tool_result_fallback

    base = runtime_safety.load_config()
    monkeypatch.setattr(runtime_safety, "load_config", lambda: {**base, **cfg, "sandbox_root": str(tmp_path)})
    prompts = []

    def model(prompt, *a, stream=False, **k):
        prompts.append(str(prompt))
        out = '{"action": "reason", "objective_complete": true}'
        return iter([out]) if stream else {"choices": [{"message": {"content": out}, "text": out}]}

    monkeypatch.setattr("services.llm.llm_gateway.run_completion", model)
    monkeypatch.setattr(agent_loop, "run_completion", model)
    monkeypatch.setattr(agent_loop, "system_overloaded", lambda: False)
    monkeypatch.setattr(agent_loop, "_save_outcome_memory", lambda *a, **k: None)
    out = agent_loop.autonomous_run("Use list_dir to list this folder", aspect_id="morrigan", allow_write=False,
                                    allow_run=False, workspace_root=str(tmp_path), conversation_id="named-refusal")
    refused = [s["result"] for s in out["steps"] if s.get("action") == "list_dir"]
    assert [r["reason"] for r in refused] == [reason], out["steps"]
    assert says in tool_result_fallback(out["steps"]) and any(says in p for p in prompts)


@pytest.mark.parametrize("message, hit", [("Use `list_dir` here", "list_dir"), ("run list_dir", "list_dir"),
                                          ("don't use list_dir", None), ("what is list_dir?", None),
                                          ("use read_file", None), ("use no_such_tool", None)])
def test_only_a_request_for_a_refused_tool_counts(message, hit):
    from services.tools.aspect_locks import refused_tool_asked_for

    cfg = {"tools_deny": ["list_dir"]}
    assert refused_tool_asked_for(message, {"aspect": "nyx", "steps": []}, cfg) == hit
    assert refused_tool_asked_for(message, {"aspect": "nyx", "steps": [{"action": "list_dir"}]}, cfg) is None


def test_a_switched_off_tool_is_not_exposed_over_mcp_or_scheduled(monkeypatch):
    from layla.tools.impl.automation import _not_schedulable
    from services.infrastructure.mcp_server import exposed_tool_names

    name, base = exposed_tool_names()[0], runtime_safety.load_config()
    assert _not_schedulable(name) == "", "PROBE BROKEN"
    monkeypatch.setattr(runtime_safety, "load_config", lambda: {**base, "tools_deny": [name]})
    assert name not in exposed_tool_names() and "turned off" in _not_schedulable(name)


def test_a_tool_that_is_switched_off_stays_off():
    from services.tools.tool_policy import resolve_effective_tools_for_route as allowed

    basics = ["read_file", "list_dir", "search_memories", "save_note"]  # these are added back when none is left
    every = allowed({}, None, "x", TOOLS, skip_intent_filter=True)
    assert set(basics) <= every, "PROBE BROKEN"
    assert allowed({"tools_deny": basics}, None, "x", TOOLS, skip_intent_filter=True) == every - set(basics)
    by_provider = {"remote_model_name": "qwen4", "tools_by_provider": {"qwen4": {"tools_deny": basics}}}
    assert allowed(by_provider, None, "x", TOOLS, skip_intent_filter=True).isdisjoint(basics)
