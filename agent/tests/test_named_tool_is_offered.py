"""A request that plainly names what a tool does is OFFERED that tool.

Live sweep (Qwen4 on Basalt, 2026-12-15): 94 of 196 plain requests were never offered the tool they asked for.
"Parse the G-code in part.gcode" got only read_file/list_dir (the category filter drops CAM tools from a "coding"
request); "Look up 'Lathe' on Wikipedia" got only fetch_url (the "research" list has no search tool). And the
recommender that ranks tools matched SUBSTRINGS: "ci" hit "specific", so check_ci topped unrelated requests, while
"Lint calc.py" never reached code_lint. On 40 fresh phrasings: 17/40 offered before, 37/40 after.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _offered(goal: str) -> frozenset:
    from layla.tools.registry import TOOLS as REG
    from services.agent.llm_decision import get_tools_for_goal

    return get_tools_for_goal(goal, workspace_root="", state={"original_goal": goal, "steps": []},
                              tools_registry=REG, valid_tools_all=frozenset(REG) | {"reason"})


def test_the_tool_a_request_names_is_offered():
    from layla.tools.registry import TOOLS as REG

    for tool, ask in [("parse_gcode", "can you break down the moves in bracket.nc g-code?"),
                      ("wiki_search", "what does wikipedia say about the Bridgeport mill"),
                      ("arxiv_search", "find recent arxiv papers on toolpath optimisation"),
                      ("hash_file", "md5 checksum of report.pdf please"),
                      ("code_lint", "run the linter on utils.py"),
                      ("git_blame", "who wrote line 10 of main.py (git blame)")]:
        assert tool in REG, f"PROBE BROKEN: {tool} is not a registered tool"
        got = _offered(ask)
        assert tool in got, f"{ask!r} was not offered {tool}: {sorted(got)}"


def test_the_tools_policy_still_wins(monkeypatch):
    import runtime_safety

    real = runtime_safety.load_config()
    assert "wiki_search" in _offered("what does wikipedia say about lathes"), "PROBE BROKEN: not offered even when allowed"
    monkeypatch.setattr(runtime_safety, "load_config", lambda *a, **k: {**real, "tools_deny": ["wiki_search"]})
    assert "wiki_search" not in _offered("what does wikipedia say about lathes"), "a denied tool was offered"


def test_recommend_matches_whole_words_not_substrings():
    from layla.tools.registry import tool_recommend

    def top(ask, n=3):
        return [r["tool"] for r in tool_recommend(ask)["recommendations"]][:n]

    assert "code_lint" in top("Lint proj/calc.py and tell me the issues.")
    picks = top("Explain the specific decision you made", 10)
    assert "check_ci" not in picks, f"'ci' inside 'specific'/'decision' matched check_ci: {picks}"


def test_a_tool_that_cannot_run_without_its_library_is_not_offered(monkeypatch):
    """Live: detect_objects was offered and chosen on a box without ultralytics, and failed."""
    import services.agent.llm_decision as ld

    monkeypatch.setattr(ld, "_module_installed", lambda m: m != "ultralytics")
    assert "detect_objects" not in _offered("detect the objects in photo.jpg")
    monkeypatch.setattr(ld, "_module_installed", lambda m: True)
    assert "detect_objects" in _offered("detect the objects in photo.jpg"), "PROBE BROKEN: not offered even when installed"


def test_structured_task_takes_the_shape_as_an_object(monkeypatch):
    import services.llm.llm_gateway as gw
    from layla.tools.impl.general import structured_llm_task

    seen = {}

    def fake(prompt, **k):
        seen["p"] = prompt
        return {"choices": [{"message": {"content": '{"a": 1}'}}]}

    monkeypatch.setattr(gw, "run_completion", fake)
    out = structured_llm_task("make it", schema_hint={"a": "int"})
    assert out["ok"] and out["json"] == {"a": 1}, out
    assert '"a": "int"' in seen["p"]


def test_a_tool_with_alternative_libraries_needs_only_one(monkeypatch):
    """code_format runs ruff or black. Live: offered with neither, approved, then "no Python formatter installed"."""
    import services.agent.llm_decision as ld

    monkeypatch.setattr(ld, "_module_installed", lambda m: m not in ("ruff", "black"))
    assert "code_format" not in _offered("format utils.py with ruff")
    monkeypatch.setattr(ld, "_module_installed", lambda m: m != "ruff")
    assert "code_format" in _offered("format utils.py with ruff"), "black alone should be enough"


def test_a_tool_whose_setting_is_off_is_not_offered(monkeypatch):
    """Live: memory_elasticsearch_search was chosen with Elasticsearch off and returned elasticsearch_disabled."""
    import runtime_safety

    real = runtime_safety.load_config()
    ask = "search elasticsearch learnings for spindle"
    monkeypatch.setattr(runtime_safety, "load_config", lambda *a, **k: {**real, "elasticsearch_enabled": False})
    assert "memory_elasticsearch_search" not in _offered(ask)
    monkeypatch.setattr(runtime_safety, "load_config", lambda *a, **k: {**real, "elasticsearch_enabled": True})
    assert "memory_elasticsearch_search" in _offered(ask), "PROBE BROKEN: not offered even when enabled"


def test_the_material_in_a_request_does_not_outvote_its_verb():
    """Live sweep: file names, URLs, quoted strings and a long payload after ':' outranked the action."""
    from layla.tools.registry import TOOLS, tool_recommend

    assert len(TOOLS) > 150, "PROBE BROKEN: tool registry not loaded"

    def top(msg, n=3):
        return [r["tool"] for r in tool_recommend(msg)["recommendations"][:n]]

    assert "hash_file" in top("Compute the sha256 of data.csv.")
    assert "extract_links" in top("List the links on https://en.wikipedia.org/wiki/Lathe (10 max).")
    assert "search_replace" in top("Across proj, preview replacing 'Shape' with 'Form' (dry run).")
    assert "summarize_text" in top("Summarize in 2 sentences: Layla runs locally. She uses a local model. "
                                   "Memory lives in SQLite. Every write needs approval.")
    assert "rename_symbol" in top("Preview renaming the function add to plus across the proj folder.")
    assert "understand_file" in top("Explain what proj/calc.py does.")
    assert "gcode_analyze" in top("how long will bracket.nc run and what feeds does it use")


def test_payload_urls_quotes_and_file_names_are_not_scored_as_words():
    from layla.tools.impl.general import _recommend_words

    w = _recommend_words("summarize in 2 sentences: layla runs locally. memory lives in sqlite. every write needs approval.")
    assert "summarize" in w and not {"memory", "sqlite", "write"} & w, w
    w = _recommend_words("list the links on https://en.wikipedia.org/wiki/lathe")
    assert {"url", "web", "links"} <= w and not {"wikipedia", "wiki", "lathe"} & w, w
    w = _recommend_words("across proj, preview replacing 'shape' with 'form' (dry run).")
    assert "preview" in w and not {"shape", "form", "run"} & w, w
    w = _recommend_words("compute the sha256 of data.csv")
    assert "csv" in w and "data" not in w, w
    w = _recommend_words(r"read c:\x\notes.md and fix " + "the typo in the second heading " * 3)
    assert {"read", "fix", "typo"} <= w, ("a drive colon is not a payload colon", w)
