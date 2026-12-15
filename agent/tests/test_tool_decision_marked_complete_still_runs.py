"""A tool decision that also says objective_complete=true must still run the tool.

Live (2026-12-12, Qwen4-35B-A3B on llama-server with the forced-write grammar): "Create a file named w_CAP.txt
containing exactly W-CAP77." produced {"action":"tool","tool":"write_file","args":{...},"objective_complete":true}. The loop routed every decision with
objective_complete to "reason", so the write was never queued and the reply said "no file was written".
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from tests.test_agent_loop import _minimal_cfg  # noqa: E402


def test_tool_decision_with_objective_complete_runs_the_tool(monkeypatch, tmp_path):
    import agent_loop

    monkeypatch.setattr(agent_loop, "system_overloaded", lambda: False)
    monkeypatch.setattr(agent_loop.runtime_safety, "load_config", lambda: _minimal_cfg(str(tmp_path)))
    monkeypatch.setattr(agent_loop.runtime_safety, "GOV_PATH", tmp_path / ".gov")  # not the real approvals file
    monkeypatch.setattr(agent_loop.runtime_safety, "load_identity", lambda: "")
    monkeypatch.setattr(agent_loop.runtime_safety, "load_personality", lambda: "")
    decisions = iter([
        {"action": "tool", "tool": "write_file", "args": {"path": "w.txt", "content": "W-1"}, "objective_complete": True,
         "priority_level": "high"},
        {"action": "reason", "tool": None, "args": {}, "objective_complete": True, "priority_level": "high"},
    ])
    monkeypatch.setattr(agent_loop, "_llm_decision", lambda *a, **k: next(decisions, {"action": "reason",
                                                                                      "objective_complete": True}))
    monkeypatch.setattr(agent_loop, "run_completion", lambda *a, **k: {"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(agent_loop.orchestrator, "select_aspect", lambda *a, **k: {"id": "morrigan", "name": "Morrigan"})
    monkeypatch.setattr(agent_loop.orchestrator, "should_deliberate", lambda *a, **k: False)
    monkeypatch.setattr(agent_loop, "_save_outcome_memory", lambda *a, **k: None)
    monkeypatch.setattr(agent_loop, "_semantic_recall", lambda *a, **k: "")
    monkeypatch.setattr(agent_loop, "_maybe_save_session_pattern_memory", lambda *a, **k: None)

    result = agent_loop.autonomous_run(goal="Create a file named w.txt containing exactly W-1.", context="", workspace_root=str(tmp_path),
                                       allow_write=True, allow_run=False, conversation_history=[], aspect_id="",
                                       show_thinking=False)
    writes = [s for s in (result.get("steps") or []) if s.get("action") == "write_file"]
    assert writes, f"the tool decision was skipped: {[s.get('action') for s in result.get('steps') or []]}"
    r = writes[0].get("result") or {}
    # gated: queued for the operator's approval, never written without it
    assert r.get("reason") == "approval_required" and r.get("approval_id"), f"write_file was not queued: {r}"
    assert not (tmp_path / "w.txt").exists(), "the write bypassed the approval gate"
