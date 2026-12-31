"""A plan step is offered the tools it names, and its tool work is seen by governance.

Live (/plans/{id}/execute): step "Verify workspace root" ran list_dir successfully yet failed governance with
"tools_required_but_no_tool_steps" - autonomous_run returns the bare run state ({"steps": [...]}) and governance
only read {"state": {"steps": [...]}}. Step "Create plan_probe_X.txt" (tools ["write_file"]) was routed without
write_file, the model chose read_file, and the step allowlist denied it.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


class _Step:
    type = "task"
    success_criteria = ""
    tools = ["list_dir"]
    description = "Verify workspace root exists"


def test_governance_sees_steps_of_a_bare_run_state():
    from services.planning.plan_step_governance import agent_run_steps, validate_step_outcome

    ran = [{"action": "list_dir", "result": {"ok": True}}]
    assert agent_run_steps({"steps": ran}) == ran
    assert agent_run_steps({"state": {"steps": ran}}) == ran
    assert agent_run_steps({}) == [] and agent_run_steps(None) == []

    ok_bare, why_bare = validate_step_outcome(_Step(), {"status": "finished", "response": "Listed it.", "steps": ran})
    assert ok_bare, why_bare
    ok_none, why_none = validate_step_outcome(_Step(), {"status": "finished", "response": "Listed it.", "steps": []})
    assert not ok_none and "no_tool_steps" in why_none, "PROBE BROKEN: governance passes with no tool work"


def test_a_plan_step_is_offered_exactly_its_tools():
    from layla.tools.registry import TOOLS as REG
    from services.agent.llm_decision import get_tools_for_goal
    from services.tools.tool_allowlist_context import clear_plan_step_tool_allowlist, set_plan_step_tool_allowlist

    g = "Create plan_probe_PLAN-afb02d.txt with exact content PLAN-afb02d"
    allv = frozenset(REG) | {"reason"}
    st = {"original_goal": g, "_allow_write": True, "steps": []}
    set_plan_step_tool_allowlist(frozenset({"write_file"}))
    try:
        offered = get_tools_for_goal(g, workspace_root="", state=dict(st), tools_registry=REG, valid_tools_all=allv)
    finally:
        clear_plan_step_tool_allowlist()
    assert offered == frozenset({"write_file", "reason"}), sorted(offered)

    free = get_tools_for_goal(g, workspace_root="", state=dict(st), tools_registry=REG, valid_tools_all=allv)
    assert free != frozenset({"write_file", "reason"}), "PROBE BROKEN: routing gives this set anyway"
