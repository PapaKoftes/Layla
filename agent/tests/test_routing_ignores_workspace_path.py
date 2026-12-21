"""Tool routing judges the operator's words, never the "[Active workspace: <path>]" line in front of them.

Live (benchmark, 2026-12-10): a workspace under ".../bench_out/data_jinx/sandbox" routed "Create a file named
w.txt containing ..." to the data-analysis family (read_csv, read_excel, sql_query) without write_file, so the
explicit write was never offered and the model wrote nothing.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _offered(goal: str) -> frozenset:
    from layla.tools.registry import TOOLS as REG
    from services.agent.llm_decision import get_tools_for_goal

    return get_tools_for_goal(goal, workspace_root="", state={"original_goal": goal, "_allow_write": True, "steps": []},
                              tools_registry=REG, valid_tools_all=frozenset(REG) | {"reason"})


def test_a_data_named_workspace_does_not_hide_write_file():
    ask = "Create a file named w_3B2CDE.txt containing exactly W-ba0d7be7."
    plain = _offered(ask)
    assert "write_file" in plain, "PROBE BROKEN: write_file is not offered even without a workspace line"
    prefixed = _offered(f"[Active workspace: C:\\bench_out\\data_jinx-20b\\sandbox]\n{ask}")
    assert "write_file" in prefixed, sorted(prefixed)
    assert not {"read_csv", "sql_query"} <= prefixed, "routed on the path: data-analysis family offered"
