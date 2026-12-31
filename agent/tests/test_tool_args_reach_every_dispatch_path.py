"""Model-supplied arguments are bound to the real signature on EVERY dispatch path.

Live on Qwen4/Basalt the generic path (core.executor.run_tool) still splatted args: `detect_objects() got an
unexpected keyword argument 'image_path'`, then 'image', then the turn gave up - invoke_tool only guarded the few
tools routed through _handle_extended_tools. A file named by a common alias is now mapped to the path argument.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.tools.tool_args import invoke_tool


def _detect(path: str, confidence: float = 0.25) -> dict:
    return {"ok": True, "path": path}


def test_a_file_alias_is_mapped_to_path():
    for alias in ("image_path", "image", "file", "filename", "file_path"):
        out = invoke_tool("detect_objects", _detect, {alias: "img.png"})
        assert out == {"ok": True, "path": "img.png"}, (alias, out)


def test_no_guessing_when_it_is_ambiguous_or_not_a_file_alias():
    out = invoke_tool("detect_objects", _detect, {"image": "a.png", "file": "b.png"})
    assert out["ok"] is False and out["accepted_args"] == ["path", "confidence"], out
    out = invoke_tool("detect_objects", _detect, {"threshold": "0.5"})
    assert out["ok"] is False


def test_the_generic_executor_binds_args(monkeypatch):
    from core import executor
    from layla.tools import registry

    monkeypatch.setitem(registry.TOOLS, "detect_objects_probe",
                        {"fn": _detect, "dangerous": False, "require_approval": False, "risk_level": "low",
                         "category": "data", "description": "probe"})
    out = executor.run_tool("detect_objects_probe", {"image_path": "img.png", "made_up": 1}, timeout_s=10)
    assert out.get("ok") is True and out.get("path") == "img.png", out
