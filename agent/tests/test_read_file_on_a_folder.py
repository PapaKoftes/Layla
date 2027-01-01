"""read_file / file_info on a folder name the files inside it, so the model can take the next step.

Live: a 7B called read_file("config") 11 times on a folder, got a bare "Not a file" each time, and never found
config/settings.ini. See layla/tools/impl/file_ops._not_a_file.
"""
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from tests.test_agent_loop import _minimal_cfg  # noqa: E402


@pytest.fixture
def sandbox(monkeypatch, tmp_path):
    import runtime_safety
    from layla.tools import sandbox_core

    cfg = _minimal_cfg(str(tmp_path))
    monkeypatch.setattr(runtime_safety, "load_config", lambda *a, **k: cfg)
    monkeypatch.setattr(runtime_safety, "GOV_PATH", tmp_path / ".gov")
    sandbox_core._sandbox_cache.clear()
    assert sandbox_core._get_sandbox() == tmp_path.resolve(), "PROBE BROKEN: the sandbox root is not tmp_path"
    (tmp_path / "config" / "old").mkdir(parents=True)
    (tmp_path / "config" / "settings.ini").write_text("max_spindle_rpm = 18000\n", encoding="utf-8")
    yield tmp_path
    sandbox_core._sandbox_cache.clear()


@pytest.mark.parametrize("tool", ["read_file", "file_info"])
def test_a_folder_lists_its_files_and_suggests_one(sandbox, tool):
    from layla.tools.impl import file_ops

    r = getattr(file_ops, tool)("config")
    assert r["ok"] is False and r["is_dir"] is True
    assert r["contains"] == ["config/settings.ini", "config/old/"]
    assert 'read_file("config/settings.ini")' in r["hint"]


def test_a_real_file_still_reads(sandbox):
    from layla.tools.impl import file_ops

    r = file_ops.read_file("config/settings.ini")
    assert r.get("ok") is True and "18000" in str(r.get("content")), r
