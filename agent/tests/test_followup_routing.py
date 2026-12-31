"""A follow-up is routed with the message before it, and one expert's question is not debated."""
import pytest

import orchestrator
import services.llm.gbnf_grammar as gg
from services.agent import goal_context as gc
from services.personality import lanes
from services.planning import cognitive_workspace as cw
from services.planning.debate_engine import should_auto_deliberate

HIST = [{"role": "user", "content": "When is a dataclass better than a dict?"},
        {"role": "assistant", "content": "When the fields are fixed."}]


@pytest.fixture()
def model(monkeypatch):
    """Records the prompts; answers with ``ids``."""
    seen = {"prompts": [], "ids": ["morrigan"]}
    monkeypatch.setattr(gg, "run_remote_choice", lambda cfg, p, c, **k: (seen["prompts"].append(p), seen["ids"])[1])
    lanes._JUDGED.clear()
    tok = gc._previous_message_var.set("")
    yield seen
    gc._previous_message_var.reset(tok)
    lanes._JUDGED.clear()


def test_the_previous_message_reaches_the_judge(model):
    aspects = orchestrator._load_aspects()
    q = "Which of them is easiest to turn into JSON?"
    gc.set_previous_message(HIST, q)
    assert lanes.judged(q, aspects, {})[0]["id"] == "morrigan"
    assert "Message before it: When is a dataclass better" in model["prompts"][0]
    gc.set_previous_message([], q)  # a new chat: no stale context, and not the cached answer either
    lanes.judged(q, aspects, {})
    assert len(model["prompts"]) == 2 and "Message before it" not in model["prompts"][1]


def test_a_two_word_follow_up_is_judged_only_with_context(model):
    aspects = orchestrator._load_aspects()
    assert lanes.judged("and why?", aspects, {}) is None
    gc.set_previous_message(HIST, "and why?")
    assert lanes.judged("and why?", aspects, {})[0]["id"] == "morrigan"


def test_the_current_message_is_not_its_own_context(model):
    gc.set_previous_message([*HIST, {"role": "user", "content": "and why?"}], "and why?")
    assert gc.get_previous_message() == HIST[0]["content"]


@pytest.mark.parametrize("ids, mode", [(["morrigan"], "solo"), (["morrigan", "nyx"], "debate"), ([], "debate"),
                                       (None, "debate")])
def test_only_a_contested_question_is_debated(model, ids, mode):
    model["ids"] = ids
    assert should_auto_deliberate("Should I use a dataclass or a dict here?", None, {}) == mode


@pytest.mark.parametrize("pick, key", [("A", "search"), ("B", "reasoning"), ("C", "tools")])
def test_the_chosen_approach_is_the_one_used(monkeypatch, pick, key):
    import services.llm.llm_gateway as gw
    import services.memory.decision_memory as dm

    calls = []
    monkeypatch.setattr(dm, "record_decision", lambda *a, **k: None)
    monkeypatch.setattr(gw, "run_completion", lambda p, **k: (
        calls.append(p), {"choices": [{"message": {"content": '{"chosen": "%s", "rationale": "r"}' % pick}}]})[1])
    out = cw.run_deliberation("refactor the parser")
    assert out["chosen_key"] == key and out["strategy_hint"] == cw.APPROACHES[key]["bias"]
    assert len(calls) == 1


def test_the_model_settles_a_question_two_aspects_claim(model):
    aspects = orchestrator._load_aspects()
    q = "How should I store the passwords of my web app's users?"
    assert len(lanes.ranked(q, aspects)) >= 2, "PROBE BROKEN: only one aspect claims it"
    model["ids"] = ["cassandra"]
    assert lanes.field_owner(q, aspects, {})["id"] == "cassandra"
    lanes._JUDGED.clear()
    model["ids"] = None  # no model server: the signals' best
    assert lanes.field_owner(q, aspects, {}) is lanes.owner(q, aspects)


@pytest.mark.parametrize("path", ["run", "stream"])
def test_both_reply_paths_pass_the_previous_message_on(monkeypatch, path):
    import agent_loop
    from services.agent.stream_handler import stream_reason

    class Stop(Exception):
        pass

    seen = []

    def select(goal, force_aspect=""):
        seen.append(gc.get_previous_message())
        raise Stop

    monkeypatch.setattr(orchestrator, "select_aspect", select)
    tok = gc._previous_message_var.set("stale")
    try:
        if path == "run":
            agent_loop.autonomous_run("Which of them is faster?", conversation_history=list(HIST))
        else:
            list(stream_reason("Which of them is faster?", conversation_history=list(HIST)))
    except Stop:
        pass
    finally:
        gc._previous_message_var.reset(tok)
    assert seen and seen[0] == HIST[0]["content"]
