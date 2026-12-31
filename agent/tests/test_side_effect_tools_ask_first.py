"""Tools that send data out, overwrite files or merge remote code wait for approval on every path."""
import subprocess

import pytest

import runtime_safety
from layla.tools.impl import git
from layla.tools.registry import TOOLS
from services.agent.decision_loop import _batchable
from services.tools import tool_permissions as tp

NEW = {"http_request": tp._EXEC_TOOLS, "git_pull": tp._EXEC_TOOLS,
       "extract_archive": tp._WRITE_TOOLS, "create_archive": tp._WRITE_TOOLS, "merge_pdf": tp._WRITE_TOOLS}


@pytest.mark.parametrize("tool", NEW)
def test_the_tool_needs_approval(tool):
    assert TOOLS[tool]["require_approval"] and tool in runtime_safety.DANGEROUS_TOOLS and tool in NEW[tool]


@pytest.mark.parametrize("tool", NEW)
def test_the_model_asking_for_it_queues_it_instead(tool, monkeypatch, tmp_path):
    from services.tools import tool_dispatch as td
    from services.tools import tool_dispatch_base as tdb
    from tests.test_tool_dispatch import _make_ctx
    al, rs, tools = td._imports()
    ran, queued = [], []
    monkeypatch.setitem(TOOLS, tool, {**TOOLS[tool], "fn": lambda **k: ran.append(k) or {"ok": True}})
    monkeypatch.setattr(al, "_write_pending", lambda i, a: queued.append(i) or "id1")
    monkeypatch.setattr(al, "_has_any_grant", lambda *a: False)
    ctx = _make_ctx(allow_run=False, allow_write=False, cfg={})
    ctx.decision = {"tool": tool, "args": {}}
    r = td.dispatch_tool_intent(tool, "do it", ctx)
    assert r.flow == "break" and queued == [tool] and ran == []


def test_a_batch_never_carries_a_tool_that_needs_approval():
    assert _batchable({"concurrency_safe": True}) and not _batchable({"concurrency_safe": True, "require_approval": True})
    assert not _batchable({"concurrency_safe": True, "dangerous": True}) and _batchable(TOOLS["fetch_url"])
    assert [n for n in NEW if _batchable(TOOLS[n])] == []


@pytest.mark.parametrize("call", [
    lambda r: git.git_pull(r, remote="--upload-pack=calc"),
    lambda r: git.git_pull(r, branch="--upload-pack=calc"),
    lambda r: git.git_push(r, remote="--receive-pack=calc"),
    lambda r: git.git_revert(r, commit="--strategy=x"),
    lambda r: git.git_clone("--upload-pack=calc", r + "/new"),
    lambda r: git.git_worktree_add(r, r + "/wt", branch="--force"),
])
def test_git_never_reads_a_value_as_an_option(call, monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(git, "inside_sandbox", lambda p: True)
    monkeypatch.setattr(runtime_safety, "load_config", lambda: {"sandbox_root": str(tmp_path)})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: ran.append(a) or pytest.fail("git ran"))
    r = call(str(tmp_path))
    assert not r["ok"] and "may not start with '-'" in r["error"] and ran == []
