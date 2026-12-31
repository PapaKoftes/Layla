"""A one-line "coding" question is answered by the agent loop, not turned into a multi-step plan.

The coordinator's complexity score has a 0.6 floor for anything the keyword router calls "coding" ("What is
my favorite color code?"), which crossed the 0.45 force-plan threshold. While the planner's JSON parsing was
broken every plan was empty so this never ran; once fixed, short questions became slow nested plan runs.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _planned(monkeypatch, tmp_path, goal: str, depth: str = "light", plan_depth: int = 0) -> bool:
    import agent_loop
    import services.planning.planner as planner_mod

    calls = []
    cfg = {
        "sandbox_root": str(tmp_path), "use_chroma": False, "knowledge_max_bytes": 0, "learnings_n": 0,
        "semantic_k": 0, "planning_enabled": True, "max_tool_calls": 3, "convo_turns": 0, "max_runtime_seconds": 20,
        "temperature": 0.0, "completion_max_tokens": 40, "telemetry_enabled": False, "performance_mode": "low",
        "decision_policy_enabled": False, "coordinator_plan_threshold": 0.45,
    }
    monkeypatch.setattr(agent_loop, "system_overloaded", lambda: False)
    monkeypatch.setattr(agent_loop.runtime_safety, "load_config", lambda: cfg)
    monkeypatch.setattr(agent_loop, "_get_effective_config", lambda bc: dict(bc))
    monkeypatch.setattr(agent_loop.runtime_safety, "load_identity", lambda: "")
    monkeypatch.setattr(agent_loop.runtime_safety, "load_personality", lambda: "")
    monkeypatch.setattr(agent_loop, "_llm_decision", lambda *a, **k: {"action": "reason", "objective_complete": True})
    monkeypatch.setattr(agent_loop, "run_completion", lambda *a, **k: {"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(agent_loop.orchestrator, "select_aspect", lambda *a, **k: {"id": "morrigan", "name": "M"})
    monkeypatch.setattr(agent_loop.orchestrator, "should_deliberate", lambda *a, **k: False)
    monkeypatch.setattr(agent_loop, "_save_outcome_memory", lambda *a, **k: None)
    monkeypatch.setattr(agent_loop, "_semantic_recall", lambda *a, **k: "")
    monkeypatch.setattr(agent_loop, "_maybe_save_session_pattern_memory", lambda *a, **k: None)
    monkeypatch.setattr(planner_mod, "create_plan", lambda *a, **k: calls.append(a) or [])
    trace = {"complexity_score": 0.6, "reasoning_depth": depth, "task_kind": "coding"}
    agent_loop.autonomous_run(goal=goal, context="", workspace_root=str(tmp_path), allow_write=False,
                              allow_run=False, conversation_history=[], aspect_id="", show_thinking=False,
                              coordinator_trace=trace, plan_depth=plan_depth)
    return bool(calls)


def test_short_coding_question_is_not_planned(monkeypatch, tmp_path):
    assert not _planned(monkeypatch, tmp_path, "What is my favorite color code?")


def test_short_deep_keyword_command_is_not_planned(monkeypatch, tmp_path):
    """Live: "Run the shell command: git --version" was classed reasoning_depth "deep" (keyword) and planned."""
    assert not _planned(monkeypatch, tmp_path, "Run the shell command: git --version", depth="deep")


def test_long_complex_request_is_still_planned(monkeypatch, tmp_path):
    long_goal = ("Go through the payment module, the retry helper and the webhook handler, work out why refunds are "
                 "sometimes applied twice under concurrent requests, and write up the sequence of calls involved. ") * 4
    assert len(long_goal) > 540, "PROBE BROKEN: goal not long enough to count as complex"
    assert _planned(monkeypatch, tmp_path, long_goal)


def test_a_plan_step_never_plans_again(monkeypatch, tmp_path):
    """Live: /plans/{id}/execute ran three nested levels of plans (each step re-planned) and never finished."""
    long_goal = ("Go through the payment module, the retry helper and the webhook handler, work out why refunds are "
                 "sometimes applied twice under concurrent requests, and write up the sequence of calls involved. ") * 4
    assert _planned(monkeypatch, tmp_path, long_goal, plan_depth=0), "PROBE BROKEN: top level should plan"
    assert not _planned(monkeypatch, tmp_path, long_goal, plan_depth=1)
