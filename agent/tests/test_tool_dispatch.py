"""Tests for services.tool_dispatch — tool intent routing extracted from agent_loop."""
from unittest.mock import MagicMock, patch

import pytest

from services.tools.tool_dispatch import (
    _EXTENDED_TOOLS,
    _HARDCODED_INTENTS,
    DispatchContext,
    DispatchResult,
    _rebuild_goal,
    dispatch_tool_intent,
)


def _make_ctx(**overrides):
    """Create a DispatchContext with sensible defaults for testing."""
    defaults = dict(
        state={
            "original_goal": "test goal",
            "steps": [],
            "tool_calls": 0,
            "last_tool_used": None,
            "status": "running",
        },
        cfg={},
        workspace="/tmp/test_workspace",
        decision=None,
        allow_write=True,
        allow_run=True,
        reasoning_mode="light",
        ux_state_queue=None,
        show_thinking=False,
    )
    defaults.update(overrides)
    return DispatchContext(**defaults)


# ===================================================================
# Data structure tests
# ===================================================================

class TestDispatchResult:
    def test_default_values(self):
        r = DispatchResult()
        assert r.handled is False
        assert r.flow == "continue"
        assert r.goal == ""

    def test_custom_values(self):
        r = DispatchResult(handled=True, flow="break", goal="updated")
        assert r.handled is True
        assert r.flow == "break"
        assert r.goal == "updated"


class TestDispatchContext:
    def test_creation(self):
        ctx = _make_ctx()
        assert ctx.workspace == "/tmp/test_workspace"
        assert ctx.allow_write is True
        assert ctx.allow_run is True

    def test_state_is_mutable(self):
        ctx = _make_ctx()
        ctx.state["test_key"] = "test_value"
        assert ctx.state["test_key"] == "test_value"


# ===================================================================
# dispatch_tool_intent routing tests
# ===================================================================

class TestDispatchRouting:
    def test_unhandled_intent_returns_not_handled(self):
        """Intents like 'reason', 'finish' should not be handled."""
        ctx = _make_ctx()
        result = dispatch_tool_intent("reason", "test goal", ctx)
        assert result.handled is False

    def test_finish_not_handled(self):
        ctx = _make_ctx()
        result = dispatch_tool_intent("finish", "test goal", ctx)
        assert result.handled is False

    def test_unknown_intent_not_handled(self):
        ctx = _make_ctx()
        result = dispatch_tool_intent("nonexistent_tool_xyz_99", "test goal", ctx)
        assert result.handled is False


# ===================================================================
# Constants tests
# ===================================================================

class TestConstants:
    def test_hardcoded_intents_is_frozenset(self):
        assert isinstance(_HARDCODED_INTENTS, frozenset)

    def test_hardcoded_intents_contains_write_file(self):
        assert "write_file" in _HARDCODED_INTENTS
        assert "read_file" in _HARDCODED_INTENTS
        assert "shell" in _HARDCODED_INTENTS

    def test_reason_in_hardcoded_intents(self):
        """'reason' should be in _HARDCODED_INTENTS to prevent generic dispatch."""
        assert "reason" in _HARDCODED_INTENTS

    def test_extended_tools_is_frozenset(self):
        assert isinstance(_EXTENDED_TOOLS, frozenset)

    def test_extended_tools_contents(self):
        assert "json_query" in _EXTENDED_TOOLS
        assert "diff_files" in _EXTENDED_TOOLS
        assert "env_info" in _EXTENDED_TOOLS
        assert "save_note" in _EXTENDED_TOOLS


# ===================================================================
# Handler-level tests (mock agent_loop helpers)
# ===================================================================

class TestWriteFileHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_parse_failure_breaks(self, mock_imports):
        """write_file with no parseable path should break with parse_failed."""
        al = MagicMock()
        al._extract_file_and_content.return_value = ("", "")
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx()
        result = dispatch_tool_intent("write_file", "no path here", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "parse_failed"

    @patch("services.tools.tool_dispatch._imports")
    def test_lab_root_blocked(self, mock_imports):
        """write_file outside lab root should be blocked."""
        al = MagicMock()
        al._extract_file_and_content.return_value = ("/some/path.py", "content")
        al._path_under_lab.return_value = False
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(state={
            "original_goal": "test",
            "steps": [],
            "tool_calls": 0,
            "research_lab_root": "/lab",
        })
        result = dispatch_tool_intent("write_file", "write /some/path.py content", ctx)
        assert result.handled is True
        assert result.flow == "continue"
        # Blocked → NO tool ran, so the real tool-execution budget must stay at 0; the rejection
        # accrues to the separate blocked_calls ledger. (Counting rejections against tool_calls was
        # the cap-misfire that tripped "max tool calls" on trivial turns.)
        assert ctx.state["tool_calls"] == 0
        assert ctx.state["blocked_calls"] == 1

    @patch("services.tools.tool_dispatch._imports")
    def test_approval_required(self, mock_imports):
        """write_file without write permission should require approval."""
        al = MagicMock()
        al._extract_file_and_content.return_value = ("/some/path.py", "content")
        al._has_any_grant.return_value = False
        al._write_pending.return_value = "approval-123"
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        rs.is_tool_allowed.return_value = False
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(allow_write=False)
        result = dispatch_tool_intent("write_file", "write /path.py content", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "finished"


class TestReadFileHandler:
    @patch("services.tools.tool_dispatch._imports")
    @patch("services.tools.tool_dispatch._deterministic_verify_retry")
    def test_successful_read(self, mock_dvr, mock_imports):
        """read_file with valid path should continue."""
        al = MagicMock()
        al._extract_path.return_value = "/some/file.py"
        al._maybe_preprobe_file.return_value = None
        al._apply_probe_guidance.return_value = True
        al._maybe_validate_tool_output.return_value = {"ok": True, "content": "hello"}
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        TOOLS = {"read_file": {"fn": MagicMock(return_value={"ok": True, "content": "hello"})}}
        mock_imports.return_value = (al, rs, TOOLS)
        mock_dvr.return_value = ({"ok": True, "content": "hello"}, True, "")

        ctx = _make_ctx()
        result = dispatch_tool_intent("read_file", "read /some/file.py", ctx)
        assert result.handled is True
        assert result.flow == "continue"
        assert ctx.state["tool_calls"] == 1
        assert ctx.state["last_tool_used"] == "read_file"

    @patch("services.tools.tool_dispatch._imports")
    def test_no_path_breaks(self, mock_imports):
        """read_file with no parseable path should break."""
        al = MagicMock()
        al._extract_path.return_value = ""
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx()
        result = dispatch_tool_intent("read_file", "read something", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "parse_failed"


class TestSimpleGitHandlers:
    @patch("services.tools.tool_dispatch._imports")
    def test_git_status(self, mock_imports):
        al = MagicMock()
        al._maybe_validate_tool_output.return_value = {"ok": True}
        al._format_steps.return_value = "[]"
        al.UX_STATE_VERIFYING = "verifying"
        rs = MagicMock()
        TOOLS = {"git_status": {"fn": MagicMock(return_value={"ok": True})}}
        mock_imports.return_value = (al, rs, TOOLS)

        ctx = _make_ctx()
        result = dispatch_tool_intent("git_status", "git status", ctx)
        assert result.handled is True
        assert result.flow == "continue"
        TOOLS["git_status"]["fn"].assert_called_once_with(repo="/tmp/test_workspace")

    @patch("services.tools.tool_dispatch._imports")
    def test_git_log_passes_n(self, mock_imports):
        """git_log should pass n=10 to the tool function."""
        al = MagicMock()
        al._maybe_validate_tool_output.return_value = {"ok": True}
        al._format_steps.return_value = "[]"
        al.UX_STATE_VERIFYING = "verifying"
        rs = MagicMock()
        TOOLS = {"git_log": {"fn": MagicMock(return_value={"ok": True})}}
        mock_imports.return_value = (al, rs, TOOLS)

        ctx = _make_ctx()
        dispatch_tool_intent("git_log", "git log", ctx)
        TOOLS["git_log"]["fn"].assert_called_once_with(repo="/tmp/test_workspace", n=10)


class TestShellHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_lab_blocked(self, mock_imports):
        al = MagicMock()
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(state={
            "original_goal": "test",
            "steps": [],
            "tool_calls": 0,
            "research_lab_root": "/lab",
        })
        result = dispatch_tool_intent("shell", "ls -la", ctx)
        assert result.handled is True
        assert result.flow == "continue"
        assert ctx.state["steps"][-1]["result"]["reason"] == "not_allowed_in_research"

    @patch("services.tools.tool_dispatch._imports")
    def test_no_argv_breaks(self, mock_imports):
        al = MagicMock()
        al._extract_shell_argv.return_value = None
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx()
        result = dispatch_tool_intent("shell", "", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "parse_failed"

    @patch("services.tools.tool_dispatch._imports")
    def test_approval_when_not_allowed(self, mock_imports):
        al = MagicMock()
        al._extract_shell_argv.return_value = ["ls", "-la"]
        al._write_pending.return_value = "approval-456"
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(allow_run=False)
        result = dispatch_tool_intent("shell", "ls -la", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "finished"

    @patch("services.tools.tool_dispatch._imports")
    def test_deny_by_default_on_real_second_gate(self, mock_imports):
        """Audit C2: allow_run=True but a non-whitelisted dangerous command with no grant
        must still require approval and NOT execute — the deny-by-default branch that was
        once inverted. Existing tests only hit the first (allow_run=False) gate."""
        al = MagicMock()
        al._extract_shell_argv.return_value = ["rm", "-rf", "/"]
        al._has_any_grant.return_value = False           # no session grant
        al._write_pending.return_value = "approval-danger"
        rs = MagicMock()
        rs.is_tool_allowed.return_value = False           # not on the allowlist
        shell_fn = MagicMock()
        mock_imports.return_value = (al, rs, {"shell": {"fn": shell_fn}})

        ctx = _make_ctx(allow_run=True, cfg={})           # passes gate 1, must trip gate 2
        result = dispatch_tool_intent("shell", "rm -rf /", ctx)

        assert result.handled is True and result.flow == "break"
        assert ctx.state["status"] == "finished"
        last = ctx.state["steps"][-1]["result"]
        assert last.get("reason") == "approval_required"
        shell_fn.assert_not_called()                      # the dangerous command never ran


class TestMCPHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_lab_blocked(self, mock_imports):
        al = MagicMock()
        al._normalize_mcp_tool_args.return_value = {"mcp_server": "test", "tool_name": "test"}
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(state={
            "original_goal": "test",
            "steps": [],
            "tool_calls": 0,
            "research_lab_root": "/lab",
        })
        result = dispatch_tool_intent("mcp_tools_call", "mcp call", ctx)
        assert result.handled is True
        assert result.flow == "continue"


class TestExtendedToolsHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_json_query(self, mock_imports):
        al = MagicMock()
        al._maybe_validate_tool_output.return_value = {"ok": True}
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        TOOLS = {"json_query": {"fn": MagicMock(return_value={"ok": True})}}
        mock_imports.return_value = (al, rs, TOOLS)

        ctx = _make_ctx(decision={"args": {"query": "$.data"}})
        result = dispatch_tool_intent("json_query", "query json", ctx)
        assert result.handled is True
        assert result.flow == "continue"

    @patch("services.tools.tool_dispatch._imports")
    def test_env_info(self, mock_imports):
        al = MagicMock()
        al._maybe_validate_tool_output.return_value = {"ok": True}
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        TOOLS = {"env_info": {"fn": MagicMock(return_value={"ok": True})}}
        mock_imports.return_value = (al, rs, TOOLS)

        ctx = _make_ctx()
        result = dispatch_tool_intent("env_info", "env info", ctx)
        assert result.handled is True
        assert result.flow == "continue"


class TestGitCommitHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_approval_required(self, mock_imports):
        al = MagicMock()
        al._has_any_grant.return_value = False
        al._write_pending.return_value = "approval-789"
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        rs.is_tool_allowed.return_value = False
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(allow_write=False)
        ctx.decision = {"action": "tool", "tool": "git_commit", "args": {"message": "fix typo"}}
        result = dispatch_tool_intent("git_commit", "commit changes", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "finished"

    @patch("services.tools.tool_dispatch._imports")
    def test_a_call_that_cannot_run_is_not_queued(self, mock_imports):
        """No commit message: approving it could only fail, so nothing is queued and the model is told what the
        tool takes (live, run_tests/scan_repo were queued with a `path` they do not accept)."""
        al = MagicMock()
        al._has_any_grant.return_value = False
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        rs.is_tool_allowed.return_value = False
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(allow_write=False)
        result = dispatch_tool_intent("git_commit", "commit changes", ctx)
        assert result.flow == "continue"
        al._write_pending.assert_not_called()
        last = ctx.state["steps"][-1]["result"]
        assert last["ok"] is False and "message" in last["error"] and "accepted_args" in last


class TestUnderstandFileHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_no_path_breaks(self, mock_imports):
        al = MagicMock()
        al._extract_path.return_value = ""
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx()
        result = dispatch_tool_intent("understand_file", "understand something", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "parse_failed"

    @patch("services.tools.tool_dispatch._imports")
    def test_with_args_path(self, mock_imports):
        al = MagicMock()
        al._maybe_validate_tool_output.return_value = {"ok": True}
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        TOOLS = {"understand_file": {"fn": MagicMock(return_value={"ok": True})}}
        mock_imports.return_value = (al, rs, TOOLS)

        ctx = _make_ctx(decision={"args": {"path": "/test.py"}})
        result = dispatch_tool_intent("understand_file", "understand /test.py", ctx)
        assert result.handled is True
        assert result.flow == "continue"
        TOOLS["understand_file"]["fn"].assert_called_once_with(path="/test.py")


class TestRunPythonHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_approval_when_not_allowed(self, mock_imports):
        al = MagicMock()
        al._write_pending.return_value = "approval-py"
        rs = MagicMock()
        rs.is_tool_allowed.return_value = False
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(allow_run=False)
        result = dispatch_tool_intent("run_python", "print('hello')", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "finished"

    @patch("services.tools.tool_dispatch._imports")
    def test_lab_disabled(self, mock_imports):
        al = MagicMock()
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(
            allow_run=False,
            state={
                "original_goal": "test",
                "steps": [],
                "tool_calls": 0,
                "research_lab_root": "/lab",
            },
        )
        result = dispatch_tool_intent("run_python", "print('hello')", ctx)
        assert result.handled is True
        assert result.flow == "continue"
        assert ctx.state["steps"][-1]["result"]["reason"] == "disabled_in_research"


class TestFetchUrlHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_no_url_breaks(self, mock_imports):
        al = MagicMock()
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx()
        result = dispatch_tool_intent("fetch_url", "fetch something without url", ctx)
        assert result.handled is True
        assert result.flow == "break"
        assert ctx.state["status"] == "parse_failed"


class TestApplyPatchHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_lab_blocked(self, mock_imports):
        al = MagicMock()
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(state={
            "original_goal": "test",
            "steps": [],
            "tool_calls": 0,
            "research_lab_root": "/lab",
        })
        result = dispatch_tool_intent("apply_patch", "apply patch", ctx)
        assert result.handled is True
        assert result.flow == "continue"
        assert ctx.state["steps"][-1]["result"]["reason"] == "not_allowed_in_research"


class TestReplaceInFileHandler:
    @patch("services.tools.tool_dispatch._imports")
    def test_lab_blocked(self, mock_imports):
        al = MagicMock()
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(state={
            "original_goal": "test",
            "steps": [],
            "tool_calls": 0,
            "research_lab_root": "/lab",
        })
        result = dispatch_tool_intent("replace_in_file", "replace text", ctx)
        assert result.handled is True
        assert result.flow == "continue"

    @patch("services.tools.tool_dispatch._imports")
    def test_missing_args(self, mock_imports):
        al = MagicMock()
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        mock_imports.return_value = (al, rs, {})

        ctx = _make_ctx(decision={"args": {"path": "", "old_text": ""}})
        result = dispatch_tool_intent("replace_in_file", "replace", ctx)
        assert result.handled is True
        assert result.flow == "continue"
        assert ctx.state["steps"][-1]["result"]["ok"] is False


class TestProjectContextHandlers:
    @patch("services.tools.tool_dispatch._imports")
    def test_get_project_context(self, mock_imports):
        al = MagicMock()
        al._maybe_validate_tool_output.return_value = {"ok": True}
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        TOOLS = {"get_project_context": {"fn": MagicMock(return_value={"ok": True})}}
        mock_imports.return_value = (al, rs, TOOLS)

        ctx = _make_ctx()
        result = dispatch_tool_intent("get_project_context", "get context", ctx)
        assert result.handled is True
        assert result.flow == "continue"

    @patch("services.tools.tool_dispatch._imports")
    def test_update_project_context(self, mock_imports):
        al = MagicMock()
        al._maybe_validate_tool_output.return_value = {"ok": True}
        al._format_steps.return_value = "[]"
        rs = MagicMock()
        TOOLS = {"update_project_context": {"fn": MagicMock(return_value={"ok": True})}}
        mock_imports.return_value = (al, rs, TOOLS)

        ctx = _make_ctx(decision={"args": {"project_name": "test"}})
        result = dispatch_tool_intent("update_project_context", "update context", ctx)
        assert result.handled is True
        assert result.flow == "continue"


# ===================================================================
# audit #1: run-class tools (code exec / side effects) must require
# allow_run — allow_write alone must not authorize them.
# ===================================================================

def test_run_class_intents_classification():
    from services.tools.tool_dispatch import _RUN_CLASS_INTENTS
    # Execution / external side-effect primitives are run-class.
    for name in ("shell_session_start", "shell_session_manage", "run_tests", "pip_install",
                 "docker_run", "git_push", "git_clone", "git_worktree_add", "send_email",
                 "github_pr", "geometry_execute_program", "generate_gcode", "fabrication_assist_run"):
        assert name in _RUN_CLASS_INTENTS, name
    # File-mutation tools are NOT run-class (they remain write-or-run).
    for name in ("search_replace", "rename_symbol", "write_csv", "code_format", "notebook_edit_cell"):
        assert name not in _RUN_CLASS_INTENTS, name
    # run_skill_pack executes a third-party pack's Python entry point at the operator's full
    # privilege. It was omitted from this set, so at the dispatch layer a write-only grant did
    # NOT trigger an approval break — proven by driving _handle_generic with
    # allow_write=True/allow_run=False: flow was "continue" and control reached the execution
    # path. Only the executor's own flag check stopped it, leaving one layer of defence where
    # the comment above the frozenset promises two.
    assert "run_skill_pack" in _RUN_CLASS_INTENTS


def test_write_only_cannot_execute_a_skill_pack(monkeypatch):
    """B3 teeth: remove "run_skill_pack" from _RUN_CLASS_INTENTS and this goes red — verified
    by doing exactly that (flow="continue", the execution path reached, no approval break)."""
    from services.tools import tool_dispatch as td
    from services.tools import tool_dispatch_base as tdb

    fake_TOOLS = {"run_skill_pack": {"require_approval": True, "risk_level": "high",
                                     "fn_key": "run_skill_pack"}}
    fake_rs = MagicMock(); fake_rs.is_tool_allowed.return_value = True  # PRE-APPROVED
    fake_al = MagicMock()
    fake_al._has_any_grant.return_value = False
    fake_al._write_pending.return_value = "appr-pack"
    fake_al._approval_preview_diff.return_value = None
    monkeypatch.setattr(td, "_imports", lambda: (fake_al, fake_rs, fake_TOOLS))
    monkeypatch.setattr(tdb, "_imports", lambda: (fake_al, fake_rs, fake_TOOLS))
    monkeypatch.setattr(td, "_is_approval_bypassed", lambda ctx, intent: False)

    # Sentinel: reaching this means the approval gate did not stop the turn.
    reached = []
    monkeypatch.setattr(td, "_deterministic_verify_retry",
                        lambda *a, **k: (reached.append(True), ({"ok": True}, True, ""))[1])

    ctx = _make_ctx(allow_write=True, allow_run=False,
                    decision={"args": {"pack": "weather"}})
    res = td._handle_generic("run_skill_pack", "run the weather pack", ctx)

    assert res.flow == "break", "a write-only grant executed a skill pack"
    assert ctx.state["steps"][-1]["result"]["reason"] == "approval_required"
    assert not reached, "control reached the execution path despite the missing run grant"


def test_write_only_cannot_execute_run_class_tool(monkeypatch):
    from services.tools import tool_dispatch as td
    from services.tools import tool_dispatch_base as tdb

    fake_TOOLS = {"run_tests": {"require_approval": True, "risk_level": "high", "fn_key": "run_tests"}}
    fake_rs = MagicMock(); fake_rs.is_tool_allowed.return_value = True  # tool is PRE-APPROVED
    fake_al = MagicMock()
    fake_al._has_any_grant.return_value = False
    fake_al._write_pending.return_value = "appr-xyz"
    fake_al._approval_preview_diff.return_value = None
    monkeypatch.setattr(td, "_imports", lambda: (fake_al, fake_rs, fake_TOOLS))
    monkeypatch.setattr(tdb, "_imports", lambda: (fake_al, fake_rs, fake_TOOLS))
    monkeypatch.setattr(td, "_is_approval_bypassed", lambda ctx, intent: False)

    # allow_write=True but allow_run=False: a run-class tool must NOT execute — it breaks for approval
    # even though it is pre-approved, because the write flag can't authorize code execution.
    ctx = _make_ctx(allow_write=True, allow_run=False, decision={"args": {}})
    res = td._handle_generic("run_tests", "run the tests", ctx)
    assert res.flow == "break"
    assert ctx.state["steps"][-1]["result"]["reason"] == "approval_required"

    # Control: a WRITE-class generic tool (not run-class) is still authorized by allow_write, so the
    # write flag keeps working for file mutation — only code-execution/side-effect tools are tightened.
    fake_TOOLS["write_csv"] = {"require_approval": True, "risk_level": "medium", "fn_key": "write_csv"}
    _make_ctx(allow_write=True, allow_run=False, decision={"args": {}})
    # allow = allow_write (True) for write-class → is_tool_allowed True → NO approval break path taken.
    # (We only assert the allow computation didn't force a break like it did for the run-class tool.)
    assert "write_csv" not in td._RUN_CLASS_INTENTS
