"""An explicit "run this command" with allow_run forces the shell tool; if nothing ran, the reply says so.

Live (jinx-20b): "Run the shell command: git --version" with allow_run produced no tool call and an INVENTED
result ("git version 2.42.0 (Apple Git-142)"). The command still goes through the approval gate.
"""
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

TOOLS = frozenset({"shell", "read_file", "write_file", "list_dir"})


@pytest.mark.parametrize("msg", ["Run the shell command: git --version", "execute `ls -la`",
                                 "Please run `pytest -q` in the repo"])
def test_explicit_command_forces_shell_when_running_is_allowed(msg):
    from services.agent.forced_tool import forced_first_tool

    assert forced_first_tool(msg, allow_write=False, allow_run=True, valid_tools=TOOLS, steps=[]) == "shell"
    assert forced_first_tool(msg, allow_write=False, allow_run=False, valid_tools=TOOLS, steps=[]) is None


@pytest.mark.parametrize("msg", ["Run the tests", "How do I run git?", "Rerun the command: x", "What does `ls` do?"])
def test_other_messages_never_force_shell(msg):
    from services.agent.forced_tool import forced_first_tool

    assert forced_first_tool(msg, allow_write=False, allow_run=True, valid_tools=TOOLS, steps=[]) is None


def test_decision_loop_hands_allow_run_to_the_decision():
    src = (AGENT_DIR / "services" / "agent" / "decision_loop.py").read_text(encoding="utf-8")
    assert 'state["_allow_run"] = bool(allow_run)' in src
    src2 = (AGENT_DIR / "services" / "agent" / "llm_decision.py").read_text(encoding="utf-8")
    assert 'allow_run=bool(state.get("_allow_run"))' in src2


def test_reply_says_when_no_command_actually_ran():
    from services.agent.turn import UNRUN_NOTE, with_write_honesty

    msg = "Run the shell command: git --version"
    out = with_write_honesty("git version 2.42.0 (Apple Git-142)", msg, [{"action": "reason", "result": "x"}])
    assert out.endswith(UNRUN_NOTE), out
    queued = [{"action": "shell", "result": {"ok": False, "reason": "approval_required"}}]
    assert with_write_honesty("Waiting for approval.", msg, queued) == "Waiting for approval."
    ran = [{"action": "shell", "result": {"ok": True, "returncode": 0, "stdout": "git version 2.51.0"}}]
    assert with_write_honesty("git version 2.51.0", msg, ran) == "git version 2.51.0"
    assert with_write_honesty("Hello.", "Say hello", []) == "Hello."


def test_routing_offers_shell_for_an_explicit_command_when_running_is_allowed():
    """Live: a "git" command routed to the git tool family only, so the forced shell call could not fire."""
    from layla.tools.registry import TOOLS as REG
    from services.agent.llm_decision import get_tools_for_goal

    g = "Run the shell command: git --version"
    allv = frozenset(REG) | {"reason"}
    on = get_tools_for_goal(g, workspace_root="", state={"original_goal": g, "_allow_run": True, "steps": []},
                            tools_registry=REG, valid_tools_all=allv)
    off = get_tools_for_goal(g, workspace_root="", state={"original_goal": g, "steps": []},
                             tools_registry=REG, valid_tools_all=allv)
    assert "shell" in on
    assert "shell" not in off, "PROBE BROKEN: shell is offered anyway, so this test proves nothing"
