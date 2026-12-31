"""A plan step that recovered is a completed step (live, Qwen4: recovered steps were failed and retried for minutes)."""
import sys
from pathlib import Path
from types import SimpleNamespace

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from services.planning.plan_step_governance import validate_step_outcome  # noqa: E402


def _step(**kw):
    return SimpleNamespace(**{"type": "analysis", "tools": [], "success_criteria": "", **kw})


def _resp(*steps):
    return {"response": "Done: the answer.", "steps": list(steps)}


def test_a_corrected_call_and_a_blocked_duplicate_do_not_fail_the_step():
    resp = _resp({"action": "read_file", "result": {"ok": False, "error": "missing path"}},
                 {"action": "read_file", "result": {"ok": True, "content": "x"}},
                 {"action": "read_file", "result": {"ok": False, "reason": "tool_loop_detected"}})
    assert validate_step_outcome(_step(), resp) == (True, "")


def test_a_last_failed_call_still_fails():
    resp = _resp({"action": "read_file", "result": {"ok": True, "content": "x"}},
                 {"action": "write_file", "result": {"ok": False, "error": "Outside sandbox"}})
    ok, why = validate_step_outcome(_step(), resp)
    assert not ok and "write_file" in why


def test_planner_filled_tools_are_not_required():
    resp = _resp()
    assert validate_step_outcome(_step(tools=["summarize_text"], tools_auto_filled=True), resp) == (True, "")
    ok, why = validate_step_outcome(_step(tools=["summarize_text"]), resp)
    assert not ok, "PROBE BROKEN: operator-listed tools must still be required"
