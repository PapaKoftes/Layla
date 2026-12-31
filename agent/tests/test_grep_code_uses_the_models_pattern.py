"""grep_code runs the pattern the model asked for, not the last word of the message.

Live (2026-12-31, all four backends): "Which file in the workspace sets max_spindle_rpm, and to what value? Search the
files, don't guess." ran grep_code(pattern="guess.") every time; nothing matched and the reply said no file sets the
value, while config/settings.ini does. The model had also guessed file_glob "*.py" for a value in an .ini.
Drives the real dispatch through autonomous_run; only the model's decisions are scripted.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from tests.test_decision_loop_repeat_answers import _harness  # noqa: E402


def _run(monkeypatch, tmp_path, args):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "machine.ini").write_text("[machine]\nmax_spindle_rpm = 18000\n", encoding="utf-8")
    calls = {"n": 0}

    def decide(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"action": "tool", "tool": "grep_code", "args": dict(args), "objective_complete": False,
                    "priority_level": "high"}
        return {"action": "reason", "objective_complete": True, "priority_level": "high"}

    _, result = _harness(monkeypatch, tmp_path, decide)
    greps = [s for s in result.get("steps") or [] if s.get("action") == "grep_code"]
    assert greps, f"PROBE BROKEN: grep_code never ran: {[s.get('action') for s in result.get('steps') or []]}"
    return str((greps[0].get("result") or {}).get("matches") or "")


def test_the_models_pattern_is_searched(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {"pattern": "max_spindle_rpm", "path": "."})
    assert "18000" in out and "machine.ini" in out, out


def test_a_wrong_file_glob_widens_to_every_file(monkeypatch, tmp_path):
    out = _run(monkeypatch, tmp_path, {"pattern": "max_spindle_rpm", "path": ".", "file_glob": "*.py"})
    assert "18000" in out, out
