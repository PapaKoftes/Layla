"""git_status / git_diff / git_log / git_branch run in the repo the model named, not always the workspace root.

Live sweep (Qwen4, 2026-12-15): "What branches does the repo folder have?" - the model named repo=<ws>/repo, the
handler replaced every arg with {"repo": workspace}, and each call failed "not a git repository".
"""
from unittest.mock import MagicMock, patch

from services.tools.tool_dispatch import DispatchContext, dispatch_tool_intent


def _ctx(decision):
    return DispatchContext(state={"original_goal": "g", "steps": [], "tool_calls": 0, "last_tool_used": None,
                                  "status": "running"},
                           cfg={}, workspace="/ws", decision=decision, allow_write=True, allow_run=True,
                           reasoning_mode="light", ux_state_queue=None, show_thinking=False)


@patch("services.tools.tool_dispatch._imports")
def test_the_models_repo_and_args_are_used(mock_imports):
    seen = []
    fn = MagicMock(side_effect=lambda **kw: seen.append(kw) or {"ok": True})
    mock_imports.return_value = (MagicMock(), MagicMock(), {"git_log": {"fn": fn}, "git_branch": {"fn": fn}})
    with patch("services.tools.tool_dispatch.invoke_tool", side_effect=lambda name, f, args: f(**args)):
        dispatch_tool_intent("git_log", "g", _ctx({"tool": "git_log", "args": {"repo": "/ws/repo", "n": 3}}))
        dispatch_tool_intent("git_branch", "g", _ctx({"tool": "git_branch", "args": {}}))
    assert seen[0] == {"repo": "/ws/repo", "n": 3}, seen
    assert seen[1] == {"repo": "/ws"}, "no repo named: the workspace is the default"
