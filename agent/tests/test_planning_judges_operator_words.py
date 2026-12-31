"""Whether to build a multi-step plan is decided on the operator's words, not on the enriched goal.

Live sweep (Qwen4, 2026-12-15): "Summarize in 2 sentences: ..." and "Analyze the G-code in part.gcode." were sent to
the planner, because the workspace line and retrieved memories made the goal long and full of planning keywords.
Every step then failed (3-5 minutes each), and the reply was a list of "step_failed" lines.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

ENRICH = "[Active workspace: C:\\ws] [User is in a coding session]\n"
MEMORIES = ("\n\n[Retrieval context]\n- Last week we planned to research and analyze the spindle build, then implement "
            "and audit the refactor of the toolpath investigation. " * 3)


def _planned(monkeypatch, op_words: str) -> bool:
    import services.planning.planner as pl
    from services.agent import run_setup

    calls = []
    monkeypatch.setattr(pl, "create_plan", lambda *a, **k: calls.append(a) or [])
    goal = ENRICH + op_words + MEMORIES
    state = {"original_goal": ENRICH + op_words, "steps": [], "coordinator_trace": {"complexity_score": 0.9}}
    run_setup._run_planning_block(
        goal=goal, state=state, cfg={"planning_enabled": True}, plan_depth=0, workspace="", context="",
        conversation_history=[], aspect_id="morrigan", active_aspect={}, _aspect_miss=False, _aspect_req="",
        show_thinking=False, ux_state_queue=None, research_mode=False, _run_cid="", allow_write=True,
        allow_run=True, plan_approved=False, reasoning_mode="deep", memory_influenced=[],
        _emit_run_telemetry=lambda *a, **k: None)
    return bool(calls)


def test_a_short_request_is_not_planned_because_of_what_was_retrieved(monkeypatch):
    assert not _planned(monkeypatch, "Analyze the G-code in part.gcode.")
    assert not _planned(monkeypatch, "Summarize in 2 sentences: Layla runs locally. She uses a local model.")


def test_a_real_planning_request_still_plans(monkeypatch):
    ask = ("Research how toolpath/arcs.py handles arcs, analyze the failing cases in tests/test_arcs.py, and plan a "
           "refactor of toolpath/arcs.py with an implementation order.")
    assert _planned(monkeypatch, ask), "PROBE BROKEN or planning disabled: a genuine planning request did not plan"


def test_a_plan_where_nothing_worked_is_not_the_answer(monkeypatch):
    """Live: the reply was "1. ...: step_failed / 2. ...: step_failed". The normal loop answers instead."""
    import services.planning.planner as pl
    from services.agent import run_setup

    plan = [{"step": 1, "task": "Read toolpath/arcs.py", "tools": ["read_file"]},
            {"step": 2, "task": "Summarize", "tools": []}]
    monkeypatch.setattr(pl, "create_plan", lambda *a, **k: plan)
    monkeypatch.setattr(pl, "validate_plan_before_execution", lambda p, **k: (p, True, ""))
    failed = {"steps_done": [{"step": 1, "result_status": "step_failed"}, {"step": 2, "result_status": "error"}],
              "summary": "1. Read toolpath/arcs.py: step_failed", "all_steps_ok": False}
    monkeypatch.setattr(pl, "execute_plan_with_optional_graph", lambda *a, **k: failed)
    ask = ("Research how toolpath/arcs.py handles arcs, analyze the failing cases in tests/test_arcs.py, and plan a "
           "refactor of toolpath/arcs.py with an implementation order.")
    state = {"original_goal": ask, "steps": [], "coordinator_trace": {}}
    out = run_setup._run_planning_block(
        goal=ask, state=state, cfg={"planning_enabled": True, "structured_retry_max_levels": 1}, plan_depth=0,
        workspace="", context="", conversation_history=[], aspect_id="morrigan", active_aspect={}, _aspect_miss=False,
        _aspect_req="", show_thinking=False, ux_state_queue=None, research_mode=False, _run_cid="", allow_write=True,
        allow_run=True, plan_approved=False, reasoning_mode="deep", memory_influenced=[],
        _emit_run_telemetry=lambda *a, **k: None)
    assert out is None, f"a plan with no working step was returned as the reply: {out and out.get('reply')!r}"
    ok = {**failed, "steps_done": [{"step": 1, "result_status": "ok"}, {"step": 2, "result_status": "step_failed"}]}
    monkeypatch.setattr(pl, "execute_plan_with_optional_graph", lambda *a, **k: ok)
    out = run_setup._run_planning_block(
        goal=ask, state={"original_goal": ask, "steps": [], "coordinator_trace": {}},
        cfg={"planning_enabled": True, "structured_retry_max_levels": 1}, plan_depth=0, workspace="", context="",
        conversation_history=[], aspect_id="morrigan", active_aspect={}, _aspect_miss=False, _aspect_req="",
        show_thinking=False, ux_state_queue=None, research_mode=False, _run_cid="", allow_write=True, allow_run=True,
        plan_approved=False, reasoning_mode="deep", memory_influenced=[], _emit_run_telemetry=lambda *a, **k: None)
    assert out and out.get("status") == "plan_completed", "PROBE BROKEN: a partly working plan did not complete"
