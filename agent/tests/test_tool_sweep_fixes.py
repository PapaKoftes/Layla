"""Tools that failed when executed for real by the live tool sweep (each had only mocked coverage before)."""
import sys
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    from layla.tools.registry import set_effective_sandbox

    set_effective_sandbox(str(tmp_path))
    import layla.tools.impl.analysis as an
    import layla.tools.impl.automation as au
    import layla.tools.impl.code as co
    import layla.tools.impl.file_ops as fo

    inside = lambda p: str(Path(p).resolve()).startswith(str(tmp_path.resolve()))  # noqa: E731
    for m in (an, au, co, fo):
        if hasattr(m, "inside_sandbox"):
            monkeypatch.setattr(m, "inside_sandbox", inside)
    yield tmp_path
    set_effective_sandbox(None)


def test_merge_pdf_works_with_current_pypdf(sandbox):
    pypdf = pytest.importorskip("pypdf")
    from layla.tools.impl.file_ops import merge_pdf

    paths = []
    for i in range(2):
        w = pypdf.PdfWriter()
        w.add_blank_page(width=72, height=72)
        p = sandbox / f"p{i}.pdf"
        with open(p, "wb") as fh:
            w.write(fh)
        paths.append(str(p))
    r = merge_pdf(paths, str(sandbox / "merged.pdf"))
    assert r.get("ok"), r
    assert len(pypdf.PdfReader(str(sandbox / "merged.pdf")).pages) == 2


def test_timestamp_convert_parses_iso_with_z_and_offset():
    from layla.tools.impl.general import timestamp_convert

    for v in ("2026-01-01T00:00:00Z", "2026-01-01T01:00:00+01:00"):
        r = timestamp_convert(v)
        assert r.get("ok") and r.get("result", "").startswith("2026-01-01T00:00:00"), (v, r)


def test_fabrication_assist_run_returns_a_result(sandbox):
    pytest.importorskip("fabrication_assist")
    from layla.tools.impl.automation import fabrication_assist_run

    r = fabrication_assist_run("a 10mm aluminium cube with a 3mm hole", workspace_root=str(sandbox))
    assert "unexpected keyword" not in str(r.get("error", "")), r
    assert r.get("ok") is True, r


def test_translate_text_reports_service_errors_instead_of_raising(monkeypatch):
    dt = pytest.importorskip("deep_translator")
    from layla.tools.impl.analysis import translate_text

    class _Boom:
        def __init__(self, *a, **k):
            pass

        def translate(self, *_a, **_k):
            raise RuntimeError("Too many requests")

    monkeypatch.setattr(dt, "GoogleTranslator", _Boom)
    import urllib.request

    def _offline(*_a, **_k):  # the next service is down too: the tool must report, not raise
        raise OSError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", _offline)
    r = translate_text("hello", target_lang="de")
    assert r.get("ok") is False and "Too many requests" in r.get("error", ""), r


def test_run_tests_uses_a_python_that_has_pytest(sandbox):
    from layla.tools.impl.code import _project_python, run_tests

    assert _project_python(sandbox) == sys.executable
    (sandbox / "test_ok.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    r = run_tests(str(sandbox))
    assert "No module named pytest" not in r.get("output", ""), r
    assert r.get("ok") is True and r.get("passed") == 1, r


def test_run_tests_prefers_the_projects_own_venv(tmp_path):
    from layla.tools.impl.code import _project_python

    exe = tmp_path / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / ("python.exe" if sys.platform == "win32" else "python")
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    assert _project_python(tmp_path) == str(exe)


def test_plot_chart_accepts_a_bare_list(sandbox):
    pytest.importorskip("matplotlib")
    from layla.tools.impl.analysis import plot_chart

    r = plot_chart([1, 3, 2], output_path=str(sandbox / "c.png"))
    assert r.get("ok"), r


def test_code_format_says_clearly_when_no_formatter_is_installed(sandbox, monkeypatch):
    import importlib.util

    from layla.tools.impl import code as co

    f = sandbox / "m.py"
    f.write_text("x=1\n", encoding="utf-8")
    monkeypatch.setattr(co, "_check_read_freshness", lambda p: None)
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda n, *a: None if n in ("ruff", "black") else real(n, *a))
    r = co.code_format(str(f))
    assert r.get("ok") is False and "no Python formatter installed" in r.get("error", ""), r
