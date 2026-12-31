""""Which file sets X? Search the files" must be offered the file-search tools, not web search.

Live (2026-12-31, every backend): the word "search" routed it to web+memory, the task type was "chat" (whose tool list
has no grep_code), and the prompt said "prefer reason". jinx-20b answered "The configuration file is config.json" from
nothing; the value is in a different file. Uses the real router and registry, not a stub.
"""
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _offered(goal: str) -> frozenset:
    from layla.tools.registry import TOOLS
    from services.agent import llm_decision as ld

    return ld.get_tools_for_goal(goal, context="", workspace_root="", state={"steps": []}, tools_registry=TOOLS,
                                 valid_tools_all=frozenset(TOOLS) | {"reason", "think"})


@pytest.mark.parametrize("goal", [
    "Which file in the workspace sets max_spindle_rpm, and to what value? Search the files, don't guess.",
    "where is MAX_RETRIES defined?",
    "Search the codebase for TODO comments",
])
def test_a_workspace_search_is_offered_grep_and_forced_to_it(goal):
    from services.agent.forced_tool import forced_first_tool
    from services.tools.intent_router import route_intent

    offered = _offered(goal)
    assert "grep_code" in offered, sorted(offered)
    assert forced_first_tool(goal, allow_write=False, valid_tools=offered, steps=[]) == "grep_code"
    hints = " ".join(route_intent(goal).routing_hints)
    assert "workspace_search" in hints and "prefer action=\"reason\"" not in hints, hints


def test_a_file_search_is_not_routed_as_web_search():
    offered = _offered("Which file in the workspace sets max_spindle_rpm, and to what value? Search the files, don't guess.")
    assert not offered & {"ddg_search", "browser_search", "wiki_search"}, sorted(offered)


@pytest.mark.parametrize("goal", ["Search the web for llama.cpp releases", "How do I search files in Python?"])
def test_web_searches_and_how_tos_are_unchanged(goal):
    from services.agent.forced_tool import forced_first_tool
    from services.tools.intent_router import route_intent

    assert forced_first_tool(goal, allow_write=False, valid_tools=_offered(goal), steps=[]) is None
    assert "workspace_search" not in " ".join(route_intent(goal).routing_hints)
