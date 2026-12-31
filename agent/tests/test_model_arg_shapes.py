"""Arguments the model sends in a different but unambiguous shape still reach the tool.

Live sweep (Qwen4 on Basalt, 2026-12-15): each of these failed a correct request.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def test_json_text_for_a_dict_or_list_argument_is_parsed():
    from services.tools.tool_args import bind_tool_args

    def tool(patch: dict | None = None, items: list | None = None, note: str = ""):
        return None

    got = bind_tool_args("t", tool, {"patch": '{"todos": ["a"]}', "items": "[1, 2]", "note": "{not json"})["args"]
    assert got == {"patch": {"todos": ["a"]}, "items": [1, 2], "note": "{not json"}, got


def test_validation_accepts_json_text_for_a_dict():
    from services.tools.tool_args import validate_tool_invocation

    d = {"tool": "update_project_memory", "args": {"patch": '{"todos": ["x"]}'}}
    err = validate_tool_invocation("update_project_memory", d, "", "")
    assert err is None, err
    assert d["args"]["patch"] == {"todos": ["x"]}


def test_tools_take_the_names_and_shapes_models_use():
    from layla.tools.impl.data import scipy_compute
    from layla.tools.impl.file_ops import base64_tool

    assert base64_tool("layla rocks", mode="encoding")["result"] == "bGF5bGEgcm9ja3M="
    r = scipy_compute("integrate", {"func": "lambda x: x**2", "a": 0, "b": 3})
    assert r["ok"] and abs(r["result"]["integral"] - 9.0) < 1e-9, r


def test_identity_accepts_value(monkeypatch):
    import layla.memory.db as db
    from layla.tools.impl.general import update_user_identity_tool

    saved = {}
    monkeypatch.setattr(db, "set_user_identity", lambda k, v: saved.update({k: v}))
    assert update_user_identity_tool(key="timezone", value="Europe/Berlin")["ok"]
    assert saved == {"timezone": "Europe/Berlin"}
    assert not update_user_identity_tool(key="timezone")["ok"], "no value: refused, not saved empty"


def test_a_one_item_list_series(monkeypatch):
    from layla.tools.impl import general

    r = general.economic_indicators(series=["A", "B"])
    assert not r["ok"] and "one series" in r["error"]


def test_a_tool_result_with_nan_can_be_sent_as_json():
    """Live: read_excel on a sheet with empty cells -> NaN -> POST /agent failed with HTTP 500 (empty reply)."""
    import json

    from services.tools.tool_args import invoke_tool

    def read_sheet(path: str) -> dict:
        return {"ok": True, "rows": [{"qty": float("nan"), "price": 2.5}], "stats": (float("inf"), 1.0)}

    out = invoke_tool("read_sheet", read_sheet, {"path": "p.xlsx"})
    json.dumps(out, allow_nan=False)
    assert out["rows"][0] == {"qty": None, "price": 2.5}


def test_scipy_inputs_beside_params_and_sp500_spelling(monkeypatch):
    from layla.tools.impl.data import scipy_compute
    from services.tools.tool_args import invoke_tool

    r = invoke_tool("scipy_compute", scipy_compute, {"operation": "integrate", "function": "x**2", "lower_bound": 0,
                                                     "upper_bound": 3})
    assert r["ok"] and abs(r["result"]["integral"] - 9.0) < 1e-9, r
    from layla.tools.impl import general

    seen = {}
    monkeypatch.setitem(sys.modules, "pandas_datareader", None)

    class _YF:
        @staticmethod
        def Ticker(sym):
            seen["sym"] = sym
            raise RuntimeError("offline")

    monkeypatch.setitem(sys.modules, "yfinance", _YF)
    general.economic_indicators(series="S&P 500")
    assert seen.get("sym") == "^GSPC", seen


def test_a_search_term_under_another_name_reaches_the_tool(tmp_path):
    # Live (Qwen4): search_codebase({"query": "return add"}) was refused - "missing required arg 'symbol'".
    from layla.tools.registry import TOOLS
    from services.tools.path_anchor import anchor_relative_paths
    from services.tools.tool_args import repair_arg_names, validate_tool_args

    fn = TOOLS["search_codebase"]["fn"]
    fixed = repair_arg_names(fn, {"query": "add"})
    assert fixed == {"symbol": "add"}, fixed
    assert repair_arg_names(fn, {"query": "a", "q": "b"}) == {"query": "a", "q": "b"}, "two candidates: no guess"
    assert repair_arg_names(fn, {"symbol": "x", "query": "y"}) == {"symbol": "x", "query": "y"}, "given: kept"
    from layla.tools import sandbox_core

    d = anchor_relative_paths({"tool": "search_codebase", "args": {"query": "add"}}, str(sandbox_core._get_sandbox()))
    assert d["args"].get("symbol") == "add", d
    assert validate_tool_args("search_codebase", d["args"]) is None


def test_a_table_file_named_as_the_data_is_read(tmp_path):
    # Live (Qwen4): cluster_data(data="data.csv") -> "could not convert string to float: 'data.csv'".
    from layla.tools import sandbox_core
    from layla.tools.impl.data import cluster_data
    from services.tools.path_anchor import anchor_relative_paths

    root = sandbox_core._get_sandbox()
    ws = root / "_probe_cluster_ws"
    ws.mkdir(exist_ok=True)
    try:
        (ws / "pts.csv").write_text("a,b\n1,1\n1.1,0.9\n9,9\n9.2,8.8\n", encoding="utf-8")
        d = anchor_relative_paths({"tool": "cluster_data", "args": {"data": ["pts.csv"], "n_clusters": 2}}, str(ws))
        assert d["args"]["data"] == str((ws / "pts.csv").resolve()), d
        r = cluster_data(**d["args"])
        assert r.get("ok"), r
        assert anchor_relative_paths({"tool": "cluster_data", "args": {"data": [[1, 2], [3, 4]]}},
                                     str(ws))["args"]["data"] == [[1, 2], [3, 4]], "real data is untouched"
    finally:
        import shutil

        shutil.rmtree(ws, ignore_errors=True)
