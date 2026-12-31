"""The final reply is told that no tool runs after it.

Live (Qwen4 on Basalt): after a failed git_diff the reply said "Let me target it directly." and after a validated
geometry program "Executing now." - and the run ended, so neither happened. The streamed path is where the UI gets
its reply, so the instruction must be in the goal handed to the stream, not checked after it.
"""
from services.agent import reasoning_handler as rh


def _stream_goal(steps):
    state = {"original_goal": "Show the uncommitted diff in the repo folder.", "steps": steps}
    run_params = {"active_aspect": {"id": "morrigan"}, "cfg": {}, "workspace": "", "_precomputed_recall": "",
                  "_dignity_boundary_prompt": "", "temperature": 0.2}
    goal, flow = rh.handle_reasoning_intent(state=state, run_params=run_params, goal="x", context="",
                                            conversation_history=[], show_thinking=False, stream_final=True,
                                            ux_state_queue=None, persona_focus_id="")
    assert flow == "return" and state["goal_for_stream"] == goal, f"PROBE BROKEN: not the stream path: {flow}"
    return goal


def test_after_tools_the_streamed_reply_is_told_nothing_runs_after_it():
    goal = _stream_goal([{"action": "git_diff", "result": {"ok": False, "error": "not a git repository"}}])
    assert "[Tool results so far]" in goal, f"PROBE BROKEN: {goal!r}"
    assert "no more tools run after it" in goal, goal


def test_a_plain_chat_reply_gets_no_tool_note():
    goal = _stream_goal([])
    assert "no more tools" not in goal and goal == "Show the uncommitted diff in the repo folder.", goal
