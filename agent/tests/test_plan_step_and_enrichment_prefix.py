"""Checks that judge the operator's words see past the enrichment prefix; a plan step's tool work is kept.

Live: "[Active workspace: ...]\\nRun the shell command: git --version" never matched the ^-anchored command
check, so shell was neither offered nor forced. And a plan step whose first run wrote the file returned an
empty reply, was re-run as "Improve this answer:" without tools, and governance failed the step on the retry.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

PREFIX = "[Active workspace: C:/ws] [User is an expert — skip basic explanations, be concise.]\n"


def test_strip_enrichment_prefix_is_exact():
    from services.prompts.prompt_optimizer import strip_enrichment_prefix as s

    assert s(PREFIX + "Run the shell command: git --version") == "Run the shell command: git --version"
    assert s("[a bracket] mid-line text stays") == "[a bracket] mid-line text stays"
    assert s("no prefix") == "no prefix"


def test_command_and_file_checks_see_the_operator_words():
    from services.agent.forced_tool import _wants_new_file, wants_command_run

    assert wants_command_run(PREFIX + "Run the shell command: git --version")
    assert not _wants_new_file(PREFIX + "How do I create a file named a.txt in Python")
    assert _wants_new_file(PREFIX + "Create a file named a.txt containing banana.")


def test_a_step_that_did_tool_work_is_not_replaced_by_a_tool_less_retry():
    from services.planning.planner import _run_agent_step

    calls = []

    def run(goal, **kw):
        calls.append(goal)
        if len(calls) == 1:
            return {"response": "", "steps": [{"action": "write_file", "result": {"ok": True}}]}
        return {"response": "Improved text, no tools", "steps": [{"action": "reason"}]}

    r = _run_agent_step(run, "Write the file", {}, [])
    assert len(calls) == 1, calls
    assert r["steps"][0]["action"] == "write_file"


def test_a_thin_tool_less_answer_is_still_retried():
    from services.planning.planner import _run_agent_step

    calls = []

    def run(goal, **kw):
        calls.append(goal)
        return {"response": "" if len(calls) == 1 else "A complete and useful answer here.", "steps": []}

    r = _run_agent_step(run, "Explain X", {}, [])
    assert len(calls) == 2 and "complete" in r["response"]
