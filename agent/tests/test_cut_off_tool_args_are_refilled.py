"""A freely chosen tool whose arguments did not fit the 80-token decision budget is asked for again, with room.

The choice of tool and its arguments share one small budget. A chosen apply_patch / run_python / long shell call was
cut off inside "args", did not parse, and the whole decision was discarded although the tool was already named.
"""
import json
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from services.llm import gbnf_grammar as gg  # noqa: E402

TOOLS = frozenset({"run_python", "read_file", "reason"})
ARGS = {"code": "print('x')\n" * 40, "cwd": "."}
FULL = json.dumps({"action": "tool", "tool": "run_python", "args": ARGS})
CUT = FULL[:200]


@pytest.fixture
def server(monkeypatch):
    """Scripted replies in place of the HTTP call; records (max_tokens, grammar) of every request."""
    import services.llm.inference_router as ir

    calls, replies = [], []

    def fake(cfg, prompt, max_tokens, *a, extra_body=None, **k):
        calls.append((max_tokens, extra_body["grammar"]))
        return {"choices": [{"message": {"content": replies.pop(0)}}]}

    monkeypatch.setattr(ir, "is_llama_cpp_server", lambda cfg: True)
    monkeypatch.setattr(ir, "run_completion_openai_compatible", fake)
    return calls, replies


def _decide(max_tokens=80):
    return gg.run_remote_gbnf_agent_decision({"llama_server_url": "http://test.invalid"}, "p", max_tokens=max_tokens,
                                             temperature=0.1, valid_tools=TOOLS)


def test_cut_off_arguments_are_asked_for_again_for_the_same_tool(server):
    calls, replies = server
    replies += [CUT, FULL]
    d = _decide()
    assert (d["action"], d["tool"], d["args"]) == ("tool", "run_python", ARGS)
    assert calls == [(80, gg.build_decision_grammar(TOOLS)),
                     (gg.ARGS_MAX_TOKENS, gg.build_forced_tool_grammar("run_python"))]


def test_a_decision_that_fits_costs_one_request(server):
    calls, replies = server
    replies += ['{"action":"tool","tool":"read_file","args":{"path":"a.txt"}}']
    assert _decide()["args"] == {"path": "a.txt"}
    assert len(calls) == 1


def test_it_asks_again_only_once(server):
    calls, replies = server
    replies += [CUT, CUT]
    assert _decide() is None
    assert len(calls) == 2


@pytest.mark.parametrize("text", [
    '{"action":"tool","tool":"run_pyth',               # the name itself was cut off
    '{"action":"tool","tool":"format_disk","args":{',  # not a tool offered this turn
    '{"action":"reason","thought":"I could use run_python',
    '{"action":"tool","tool":"reason","args":{',
    "",
])
def test_no_tool_is_guessed(text):
    assert gg.cut_off_tool_choice(text, TOOLS) is None
