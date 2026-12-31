"""Tools that run without approval must not write outside the sandbox or replace a file, and git_stash must ask
before it changes the working tree. Driven the way the agent loop does: anchor the args, then dispatch."""
import subprocess
import sys
import types
from pathlib import Path

import pytest

import runtime_safety
from layla.tools import sandbox_core
from layla.tools.registry import TOOLS
from services.tools import tool_dispatch as td
from services.tools import tool_permissions as tp
from services.tools.path_anchor import anchor_relative_paths
from tests.test_tool_dispatch import _make_ctx

KEEP = b"the operator's own file"
# tool -> (its output argument, file suffix, the rest of a valid call)
WRITERS = {
    "plot_chart": ("output_path", ".png", {"data": {"labels": ["a", "b"], "values": [1, 2]}}),
    "plot_scatter": ("output_path", ".png", {"x": [1, 2, 3], "y": [2, 4, 7]}),
    "plot_histogram": ("output_path", ".png", {"data": [1, 2, 2, 3], "show_kde": False}),
    "tts_speak": ("output_path", ".wav", {"text": "hello"}),
    "image_resize": ("output_path", ".png", {"path": "in.png", "width": 4}),
    "generate_qr": ("output_path", ".png", {"data": "hello"}),
    "db_backup": ("backup_path", ".db", {"db_path": "in.db"}),
}


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A real sandbox with the inputs in it, next to a folder that is outside it."""
    PIL = pytest.importorskip("PIL.Image")
    pytest.importorskip("matplotlib")
    root = tmp_path / "box"
    root.mkdir()
    (tmp_path / "outside").mkdir()
    PIL.new("RGB", (8, 8)).save(root / "in.png")
    (root / "in.db").write_bytes(b"new database")
    cfg = {**runtime_safety.load_config(), "sandbox_root": str(root)}
    monkeypatch.setattr(runtime_safety, "load_config", lambda: dict(cfg))
    monkeypatch.setattr(sandbox_core, "_sandbox_cache", {})
    assert sandbox_core._get_sandbox() == root.resolve(), "PROBE BROKEN: the tools use another sandbox"

    import services.infrastructure.tts as tts
    monkeypatch.setattr(tts, "speak_to_bytes", lambda *a, **k: b"RIFF new audio")

    class _QR:  # qrcode is an optional package
        def __init__(self, **k): pass
        def add_data(self, d): pass
        def make(self, fit=True): pass
        def make_image(self, **k): return PIL.new("RGB", (8, 8))
    monkeypatch.setitem(sys.modules, "qrcode", types.SimpleNamespace(QRCode=_QR))
    return root


def _dispatch(monkeypatch, box, tool, args, **ctx_over):
    """-> (result the model sees, calls queued for approval)"""
    al, _, _ = td._imports()
    queued = []
    monkeypatch.setattr(al, "_write_pending", lambda i, a: queued.append((i, dict(a))) or "id1")
    monkeypatch.setattr(al, "_has_any_grant", lambda *a: False)
    decision = anchor_relative_paths({"tool": tool, "args": dict(args)}, str(box))
    ctx = _make_ctx(**{"allow_run": False, "allow_write": False, "workspace": str(box), **ctx_over})
    ctx.decision = decision
    td.dispatch_tool_intent(tool, "do it", ctx)
    return ctx.state["steps"][-1]["result"], queued


def _written(result):
    return Path(result.get("path") or result.get("output_path") or result.get("output") or result.get("backup"))


@pytest.mark.parametrize("tool", WRITERS)
def test_a_new_file_inside_the_sandbox_needs_no_approval(tool, box, monkeypatch):
    key, suffix, args = WRITERS[tool]
    r, queued = _dispatch(monkeypatch, box, tool, {**args, key: "new" + suffix})
    assert r["ok"] and not queued and _written(r) == (box / f"new{suffix}").resolve() and _written(r).stat().st_size


@pytest.mark.parametrize("name", ["new", "theirs"])
@pytest.mark.parametrize("tool", WRITERS)
def test_a_path_outside_the_sandbox_is_refused(tool, name, box, monkeypatch):
    key, suffix, args = WRITERS[tool]
    outside = box.parent / "outside"
    (outside / f"theirs{suffix}").write_bytes(KEEP)
    r, _ = _dispatch(monkeypatch, box, tool, {**args, key: str(outside / (name + suffix))})
    assert r["ok"] is False and "outside sandbox" in r["error"].lower()
    assert [p.read_bytes() for p in outside.iterdir()] == [KEEP]


@pytest.mark.parametrize("tool", WRITERS)
def test_an_existing_file_is_kept(tool, box, monkeypatch):
    key, suffix, args = WRITERS[tool]
    mine = box / f"mine{suffix}"
    mine.write_bytes(KEEP)
    r, _ = _dispatch(monkeypatch, box, tool, {**args, key: mine.name})
    assert r["ok"] is False and "overwrite" in r["error"] and mine.read_bytes() == KEEP


@pytest.mark.parametrize("value", [True, "true", 1])
@pytest.mark.parametrize("tool", WRITERS)
def test_replacing_a_file_is_queued_and_runs_once_approved(tool, value, box, monkeypatch):
    from services.tools.tool_args import invoke_tool

    key, suffix, args = WRITERS[tool]
    mine = box / f"mine{suffix}"
    mine.write_bytes(KEEP)
    r, queued = _dispatch(monkeypatch, box, tool, {**args, key: mine.name, "overwrite": value})
    assert r["reason"] == "approval_required" and [q[0] for q in queued] == [tool] and mine.read_bytes() == KEEP
    done = invoke_tool(tool, TOOLS[tool]["fn"], queued[0][1])  # what POST /approve runs
    assert done["ok"] and mine.read_bytes() != KEEP


@pytest.mark.parametrize("tool", WRITERS)
def test_without_a_path_each_call_gets_its_own_file(tool, box, monkeypatch):
    _, _, args = WRITERS[tool]
    a, _ = _dispatch(monkeypatch, box, tool, args)
    b, queued = _dispatch(monkeypatch, box, tool, args)
    assert a["ok"] and b["ok"] and not queued
    if tool == "generate_qr":
        assert a["base64"]  # no path: the image comes back inline
        return
    assert _written(a) != _written(b) and _written(a).is_file() and _written(b).is_file()


@pytest.mark.parametrize("tool", ["plot_chart", "plot_scatter", "plot_histogram"])
def test_the_suffix_matplotlib_adds_does_not_hide_an_existing_file(tool, box, monkeypatch):
    mine = box / "report.png"
    mine.write_bytes(KEEP)
    r, _ = _dispatch(monkeypatch, box, tool, {**WRITERS[tool][2], "output_path": "report"})
    assert r["ok"] is False and mine.read_bytes() == KEEP


# ---- git_stash: per action ------------------------------------------------------------------------------------

@pytest.fixture
def repo(box):
    def git(*a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=box, check=True,
                              capture_output=True, text=True).stdout
    git("init", "-q")
    git("config", "user.name", "t")
    git("config", "user.email", "t@t")
    (box / "f.txt").write_text("one", encoding="utf-8")
    git("add", "f.txt")
    git("commit", "-qm", "x")
    (box / "f.txt").write_text("unsaved work", encoding="utf-8")
    return box


@pytest.mark.parametrize("args", [{}, {"action": "list"}])
def test_listing_stashes_is_free(args, repo, monkeypatch):
    r, queued = _dispatch(monkeypatch, repo, "git_stash", args)
    assert r["ok"] and not queued


@pytest.mark.parametrize("action", ["push", "pop", "apply"])
def test_changing_stash_actions_ask_first(action, repo, monkeypatch):
    r, queued = _dispatch(monkeypatch, repo, "git_stash", {"action": action}, allow_write=True, allow_run=True)
    assert r["reason"] == "approval_required" and queued[0][1]["action"] == action
    assert (repo / "f.txt").read_text(encoding="utf-8") == "unsaved work"


# ---- the paths that have no approval step ----------------------------------------------------------------------

GATED = [("git_stash", {"action": "pop"}), ("extract_frames", {"overwrite": True})] + [(t, {"overwrite": True}) for t in WRITERS]
FREE = [("extract_frames", {}), ("git_stash", {}), ("git_stash", {"action": "list"})] + [(t, {}) for t in WRITERS]


def test_scheduler_and_executor_follow_the_same_rule(monkeypatch):
    from layla.tools.impl.automation import _not_schedulable

    try:
        tp.set_tool_permissions(allow_write=False, allow_run=True)
        for tool, args in GATED:
            assert "needs approval" in _not_schedulable(tool, args) and not tp.check_tool_permission(tool, args)[0]
        for tool, args in FREE:
            assert _not_schedulable(tool, args) == "" and tp.check_tool_permission(tool, args)[0]
        tp.set_tool_permissions(allow_write=True, allow_run=False)
        assert all(tp.check_tool_permission(tool, args)[0] for tool, args in GATED)
    finally:
        tp.clear_tool_permissions()


@pytest.mark.parametrize("tool,args", GATED)
def test_safe_mode_still_asks_when_the_bypass_is_on(tool, args):
    from services.tools.tool_dispatch_base import _is_approval_bypassed

    assert not _is_approval_bypassed(_make_ctx(cfg={"safe_mode": True, "tool_approval_bypass": True}), tool)


def test_a_tool_that_sometimes_asks_never_joins_a_batch():
    from services.agent.decision_loop import _batchable

    assert not _batchable({"concurrency_safe": True, "approval_unless": {"overwrite": [False]}})


# ---- extract_frames: writes many files into a folder ------------------------------------------------------------

@pytest.fixture
def video(box):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    w = cv2.VideoWriter(str(box / "v.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 5, (32, 32))
    for i in range(10):
        w.write(np.full((32, 32, 3), i * 20, dtype=np.uint8))
    w.release()
    assert (box / "v.avi").stat().st_size, "PROBE BROKEN: no video was written"
    return box


def test_frames_go_to_a_new_folder_without_approval(video, monkeypatch):
    r, queued = _dispatch(monkeypatch, video, "extract_frames", {"path": "v.avi", "output_dir": "frames"})
    assert r["ok"] and not queued and r["frames_extracted"] and list((video / "frames").glob("frame_*.png"))


def test_frames_outside_the_sandbox_are_refused(video, monkeypatch):
    out = video.parent / "outside" / "frames"
    r, _ = _dispatch(monkeypatch, video, "extract_frames", {"path": "v.avi", "output_dir": str(out)})
    assert r["ok"] is False and "outside sandbox" in r["error"].lower() and not out.exists()


def test_existing_frames_are_kept_until_approved(video, monkeypatch):
    from services.tools.tool_args import invoke_tool

    mine = video / "frames" / "frame_0001.png"
    mine.parent.mkdir()
    mine.write_bytes(KEEP)
    args = {"path": "v.avi", "output_dir": "frames"}
    r, _ = _dispatch(monkeypatch, video, "extract_frames", args)
    assert r["ok"] is False and "overwrite" in r["error"] and mine.read_bytes() == KEEP
    r, queued = _dispatch(monkeypatch, video, "extract_frames", {**args, "overwrite": True})
    assert r["reason"] == "approval_required" and mine.read_bytes() == KEEP
    assert invoke_tool("extract_frames", TOOLS["extract_frames"]["fn"], queued[0][1])["ok"] and mine.read_bytes() != KEEP


def test_frames_without_a_folder_never_share_one(video, monkeypatch):
    a, _ = _dispatch(monkeypatch, video, "extract_frames", {"path": "v.avi"})
    b, queued = _dispatch(monkeypatch, video, "extract_frames", {"path": "v.avi"})
    assert a["ok"] and b["ok"] and not queued and a["output_dir"] != b["output_dir"]
