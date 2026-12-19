"""Handlers use the model's arguments, mine only the operator's words, and git explains its failures.

Live sweep (Qwen4 on Basalt, 2026-12-15):
- glob_files: "Find all .py files under proj." ran with pattern "proj." (the request's last word), twice.
- apply_patch: took "workspace:" from the "[Active workspace: C:\\...]" line as the file to patch.
- git_status in a folder that is not a repository: {"ok": false, "output": ""} - no reason, so the model
  repeated the call instead of looking for the repository.
- git_add dropped files=["a.txt"] and staged "." instead.
"""
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from services.tools.tool_dispatch import DispatchContext, _operator_text, dispatch_tool_intent  # noqa: E402


def _ctx(decision, original_goal="g"):
    return DispatchContext(state={"original_goal": original_goal, "steps": [], "tool_calls": 0,
                                  "last_tool_used": None, "status": "running"},
                           cfg={}, workspace="/ws", decision=decision, allow_write=True, allow_run=True,
                           reasoning_mode="light", ux_state_queue=None, show_thinking=False)


def test_operator_text_drops_the_workspace_line():
    ctx = _ctx({}, "[Active workspace: C:\\Users\\x\\ws]\nApply this patch to notes.md")
    assert _operator_text(ctx, "") == "Apply this patch to notes.md"


@patch("services.tools.tool_dispatch._base_tool_handler")
@patch("services.tools.tool_dispatch._imports")
def test_glob_uses_the_models_pattern(mock_imports, base):
    mock_imports.return_value = (MagicMock(), MagicMock(), {"glob_files": {"fn": MagicMock()}})
    dispatch_tool_intent("glob_files", "Find all .py files under proj.",
                         _ctx({"tool": "glob_files", "args": {"pattern": "**/*.py", "root": "/ws/proj"}}))
    assert base.call_args.kwargs["args"] == {"pattern": "**/*.py", "root": "/ws/proj"}


def test_git_says_why_it_failed(tmp_path, monkeypatch):
    import layla.tools.impl.git as g

    monkeypatch.setattr(g, "inside_sandbox", lambda p: True)
    out = g.git_status(str(tmp_path))
    assert out["ok"] is False and "not a git repository" in out.get("error", "").lower(), out


def test_git_add_stages_the_files_it_was_given(tmp_path, monkeypatch):
    import layla.tools.impl.git as g

    monkeypatch.setattr(g, "inside_sandbox", lambda p: True)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for n in ("a.txt", "b.txt"):
        (tmp_path / n).write_text(n, encoding="utf-8")
    assert g.git_add(str(tmp_path), files=["a.txt"])["ok"]
    staged = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=tmp_path, capture_output=True,
                            text=True).stdout.split()
    assert staged == ["a.txt"], staged
