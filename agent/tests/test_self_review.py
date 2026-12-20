"""Self-reflection: a found error is appended in both reply paths; everything else leaves the answer alone."""
import pytest

import services.llm.llm_gateway as gw
from services.agent.self_review import correction

LONG = "A binary search needs O(log n) comparisons because each step halves the range. " * 4
ON = {"enable_self_reflection": True}
WRONG = "WRONG: The data must be sorted by the search key."


@pytest.fixture()
def reviewer(monkeypatch):
    seen = {"prompts": [], "reply": WRONG}
    monkeypatch.setattr(gw, "run_completion", lambda p, **k: (
        seen["prompts"].append(p), {"choices": [{"message": {"content": seen["reply"]}}]})[1])
    return seen


def test_a_doubt_becomes_a_visible_second_look(reviewer):
    assert correction("What does binary search need?", LONG, ON) == (
        "\n\n**Second look** (may itself be wrong): The data must be sorted by the search key.")
    assert LONG.strip()[:200] in reviewer["prompts"][0] and "What does binary search need?" in reviewer["prompts"][0]


@pytest.mark.parametrize("reply", ["OK", "", "WRONG:", "WRONG: no", "The answer is WRONG: it is fine, mostly."])
def test_anything_but_a_clear_error_changes_nothing(reviewer, reply):
    reviewer["reply"] = reply
    assert correction("q", LONG, ON) == ""


@pytest.mark.parametrize("goal, answer, cfg", [
    ("q", LONG, {}), ("q", LONG, {**ON, "skip_self_reflection": True}),
    ("q", "Short.", ON), ("q\n\n[Tool results so far]:\nx", LONG, ON),
    ("q", LONG, {**ON, "self_reflection_min_length": 5000})])
def test_these_turns_are_not_reviewed(reviewer, goal, answer, cfg):
    assert correction(goal, answer, cfg) == "" and reviewer["prompts"] == []


def test_a_failing_reviewer_keeps_the_answer(monkeypatch):
    def down(*a, **k):
        raise TimeoutError

    monkeypatch.setattr(gw, "run_completion", down)
    assert correction("q", LONG, ON) == ""


def _fake_model(p, **k):
    if p.startswith("Check the answer below"):
        return {"choices": [{"message": {"content": WRONG}}]}
    return iter([LONG]) if k.get("stream") else {"choices": [{"message": {"content": LONG}}]}


@pytest.mark.parametrize("skip", [False, True])
def test_the_streamed_reply_ends_with_the_correction(monkeypatch, skip):
    import runtime_safety
    from services.agent.stream_handler import stream_reason

    cfg = {**runtime_safety.load_config(), "enable_self_reflection": True}
    monkeypatch.setattr(runtime_safety, "load_config", lambda: dict(cfg))
    monkeypatch.setattr(gw, "run_completion", _fake_model)
    out = "".join(stream_reason("Explain what a binary search needs to work", skip_self_reflection=skip,
                                reasoning_mode_override="light"))
    assert LONG.strip() in out
    assert out.endswith("**Second look** (may itself be wrong): The data must be sorted by the search key.") is not skip


def test_the_unstreamed_reply_gets_it_after_the_title_tag_is_removed(monkeypatch):
    import agent_loop
    from services.agent import reasoning_handler as rh

    def model(p, **k):
        out = _fake_model(p)
        if out["choices"][0]["message"]["content"] == LONG:
            out["choices"][0]["message"]["content"] = LONG + "[EARNED_TITLE: Halver]"
        return out

    monkeypatch.setattr(gw, "run_completion", model)
    monkeypatch.setattr(agent_loop, "run_completion", model)
    q = "Explain what a binary search needs to work"
    state = {"original_goal": q, "steps": [], "status": "running"}
    rh.handle_reasoning_intent(
        state=state, goal=q, context="", conversation_history=[], show_thinking=False, stream_final=False,
        ux_state_queue=None, persona_focus_id="",
        run_params={"active_aspect": {"id": "morrigan"}, "cfg": dict(ON), "workspace": "", "_precomputed_recall": "",
                    "_dignity_boundary_prompt": "", "temperature": 0.2})
    reply = str(state["steps"][-1]["result"])
    assert "**Second look** (may itself be wrong): The data must be sorted" in reply
    assert "EARNED_TITLE" not in reply
