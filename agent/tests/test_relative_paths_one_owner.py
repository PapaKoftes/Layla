"""Relative tool paths mean the request's workspace, for every step that touches them.

The file tools joined a relative path to the configured sandbox_root while the approval preview joined it to the
request's workspace_root. With the workspace a sub-folder of the sandbox (the UI's normal case), read_file
{"path": "notes.md"} missed the workspace's notes.md, and an approved write showed a diff of one file and wrote
another. services/tools/path_anchor.py is now the single owner.
"""
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from tests.test_agent_loop import _minimal_cfg  # noqa: E402


@pytest.fixture
def sandbox(monkeypatch, tmp_path):
    import runtime_safety
    from layla.tools import sandbox_core

    cfg = _minimal_cfg(str(tmp_path))
    monkeypatch.setattr(runtime_safety, "load_config", lambda *a, **k: cfg)
    monkeypatch.setattr(runtime_safety, "GOV_PATH", tmp_path / ".gov")  # never the real approvals file
    sandbox_core._sandbox_cache.clear()
    ws = tmp_path / "proj"
    ws.mkdir()
    assert sandbox_core._get_sandbox() == tmp_path.resolve(), "PROBE BROKEN: the sandbox root is not tmp_path"
    yield tmp_path, ws
    sandbox_core._sandbox_cache.clear()


def test_relative_args_are_joined_to_the_workspace(sandbox):
    from services.tools.path_anchor import anchor_relative_paths

    root, ws = sandbox
    d = anchor_relative_paths({"action": "tool", "tool": "read_file", "args": {"path": "notes.md"},
                               "batch_tools": [{"tool": "list_dir", "args": {"path": "."}}]}, str(ws))
    assert d["args"]["path"] == str((ws / "notes.md").resolve())
    assert d["batch_tools"][0]["args"]["path"] == str(ws.resolve())
    # the workspace's own folder name repeated as a prefix ("proj/notes.md" inside proj) means the same file
    named = anchor_relative_paths({"tool": "read_file", "args": {"path": "proj/notes.md"}}, str(ws))
    assert named["args"]["path"] == str((ws / "notes.md").resolve())
    (ws / "proj").mkdir()  # ...unless a real sub-folder by that name exists
    real = anchor_relative_paths({"tool": "read_file", "args": {"path": "proj/notes.md"}}, str(ws))
    assert real["args"]["path"] == str((ws / "proj" / "notes.md").resolve())
    # absolute paths, git's repo-relative path, workspace == sandbox, and a workspace outside the sandbox: untouched
    absolute = str(root / "other.md")
    assert anchor_relative_paths({"tool": "read_file", "args": {"path": absolute}}, str(ws))["args"]["path"] == absolute
    g = anchor_relative_paths({"tool": "git_add", "args": {"path": "a.py", "repo": "."}}, str(ws))
    assert g["args"] == {"path": "a.py", "repo": str(ws.resolve())}
    assert anchor_relative_paths({"tool": "read_file", "args": {"path": "n.md"}}, str(root))["args"]["path"] == "n.md"
    outside = root.parent / f"{root.name}_outside"
    outside.mkdir(exist_ok=True)
    assert anchor_relative_paths({"tool": "read_file", "args": {"path": "n.md"}}, str(outside))["args"]["path"] == "n.md"


def _run(monkeypatch, root, ws, decisions, goal, allow_write=False):
    import agent_loop

    monkeypatch.setattr(agent_loop, "system_overloaded", lambda: False)
    monkeypatch.setattr(agent_loop.runtime_safety, "load_identity", lambda: "")
    monkeypatch.setattr(agent_loop.runtime_safety, "load_personality", lambda: "")
    it = iter(decisions)
    monkeypatch.setattr(agent_loop, "_llm_decision", lambda *a, **k: next(it, {"action": "reason",
                                                                                "objective_complete": True}))
    monkeypatch.setattr(agent_loop, "run_completion", lambda *a, **k: {"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(agent_loop.orchestrator, "select_aspect", lambda *a, **k: {"id": "morrigan", "name": "Morrigan"})
    monkeypatch.setattr(agent_loop.orchestrator, "should_deliberate", lambda *a, **k: False)
    monkeypatch.setattr(agent_loop, "_save_outcome_memory", lambda *a, **k: None)
    monkeypatch.setattr(agent_loop, "_semantic_recall", lambda *a, **k: "")
    monkeypatch.setattr(agent_loop, "_maybe_save_session_pattern_memory", lambda *a, **k: None)
    return agent_loop.autonomous_run(goal=goal, context="", workspace_root=str(ws), allow_write=allow_write,
                                     allow_run=False, conversation_history=[], aspect_id="", show_thinking=False)


def test_read_file_finds_the_workspace_file_not_the_sandbox_one(monkeypatch, sandbox):
    root, ws = sandbox
    (ws / "notes.md").write_text("WS-TOKEN-7", encoding="utf-8")
    (root / "notes.md").write_text("SANDBOX-DECOY", encoding="utf-8")
    result = _run(monkeypatch, root, ws, [
        {"action": "tool", "tool": "read_file", "args": {"path": "notes.md"}, "priority_level": "high"},
    ], "Read notes.md and tell me what it says.")
    reads = [s for s in result.get("steps") or [] if s.get("action") == "read_file"]
    assert reads, f"PROBE BROKEN: read_file never ran: {[s.get('action') for s in result.get('steps') or []]}"
    text = str(reads[-1].get("result"))
    assert "WS-TOKEN-7" in text and "SANDBOX-DECOY" not in text, f"read the wrong notes.md: {text[:300]}"


def test_an_approved_write_lands_where_its_preview_pointed(monkeypatch, sandbox):
    import json

    import runtime_safety

    root, ws = sandbox
    result = _run(monkeypatch, root, ws, [
        {"action": "tool", "tool": "write_file", "args": {"path": "w.txt", "content": "W-9"}, "priority_level": "high"},
    ], "Create a file named w.txt containing exactly W-9.", allow_write=True)
    writes = [s for s in result.get("steps") or [] if s.get("action") == "write_file"]
    r = (writes[-1].get("result") if writes else None) or {}
    assert r.get("reason") == "approval_required", f"PROBE BROKEN: the write was not queued: {r}"
    pf = runtime_safety.GOV_PATH / "pending.json"
    pend = [p for p in json.loads(pf.read_text(encoding="utf-8")) if p.get("id") == r.get("approval_id")]
    assert pend, "PROBE BROKEN: the queued approval is not in the pending list"
    args = pend[0].get("args") or {}
    assert args.get("path") == str((ws / "w.txt").resolve()), f"the approval targets the wrong file: {args}"
    assert not (ws / "w.txt").exists() and not (root / "w.txt").exists(), "the write bypassed the approval gate"


def test_the_decision_loop_anchors_before_dispatch():
    import ast

    src = (AGENT_DIR / "services" / "agent" / "decision_loop.py").read_text(encoding="utf-8")
    calls = [n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)
             and getattr(n.func, "id", None) == "anchor_relative_paths"]
    assert calls, "decision_loop no longer anchors relative paths"
