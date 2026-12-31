"""An explicit "change this file" request is offered a tool that can change it.

Live (Qwen4-35B-A3B, 2026-12-12): "In cfg_X.txt change the color from blue to green. Keep the other line." was
offered only read-only tools (plus write_files_batch) by the visibility cap, so the model re-read the file until
the loop guard blocked it: edit_file failed in every benchmark round.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _offered(goal: str, ws: str, allow_write: bool = True) -> frozenset:
    from layla.tools.registry import TOOLS as REG
    from services.agent.llm_decision import get_tools_for_goal

    return get_tools_for_goal(goal, workspace_root=ws,
                              state={"original_goal": goal, "_allow_write": allow_write, "steps": [], "workspace_root": ws},
                              tools_registry=REG, valid_tools_all=frozenset(REG) | {"reason"})


def test_change_a_named_file_offers_replace_and_write(tmp_path):
    (tmp_path / "cfg_X.txt").write_text("color=blue\nsize=3\n", encoding="utf-8")
    ask = "In cfg_X.txt change the color from blue to green. Keep the other line."
    got = _offered(ask, str(tmp_path))
    assert {"replace_in_file", "write_file"} <= got, sorted(got)


def test_not_offered_without_write_permission_or_for_a_question(tmp_path):
    (tmp_path / "cfg_X.txt").write_text("color=blue\n", encoding="utf-8")
    from services.agent.forced_tool import wants_file_edit

    assert wants_file_edit("In cfg_X.txt change the color to green.", str(tmp_path))
    assert not wants_file_edit("How do I change the color in cfg_X.txt?", str(tmp_path)), "a question is not an edit"
    assert not wants_file_edit("In missing.txt change the color to green.", str(tmp_path)), "file must exist"


def test_an_edit_request_counts_as_explicit_for_policy_caps(tmp_path):
    (tmp_path / "cfg_X.txt").write_text("color=blue\n", encoding="utf-8")
    from services.safety.decision_policy import operator_requested_write

    st = {"original_goal": "In cfg_X.txt change the color to green.", "_allow_write": True, "workspace_root": str(tmp_path)}
    assert operator_requested_write(st)
    assert not operator_requested_write({**st, "_allow_write": False})


def test_a_rejected_call_tells_the_model_what_was_wrong():
    """Live: the model saw only "replace_in_file: tool_args_validation_failed" and never learned the arg names."""
    from services.infrastructure.agent_loop_formatting import format_tool_steps_for_prompt

    out = format_tool_steps_for_prompt([{"action": "replace_in_file", "result": {
        "ok": False, "error": "tool_args_validation_failed",
        "message": "replace_in_file: missing required arg 'old_text'"}}])
    assert "old_text" in out, out


def test_step_summary_has_no_mojibake():
    from services.agent.step_formatting import summarize_steps_deterministic

    s = summarize_steps_deterministic([{"action": "read_file", "result": {"ok": True}}] * 7, keep_last=2)
    assert "read_file -> ok" in s, repr(s)
