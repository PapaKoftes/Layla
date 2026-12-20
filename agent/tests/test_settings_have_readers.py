"""Every setting we ship does something.

A switch nobody reads looks like a feature. Nineteen had piled up, one of them (self-reflection) visible in Settings
long after the code behind it was lost in a refactor. Declaring, tuning or copying a key does not count as reading it."""
import ast
import json
import re
from pathlib import Path

AGENT = Path(__file__).resolve().parent.parent
REPO = AGENT.parent
CODE_DIRS = [AGENT, REPO / "discord_bot", REPO / "transports", REPO / "launcher", REPO / "cursor-layla-mcp"]
SKIP = {"tests", "__pycache__", "node_modules", ".venv", "build", "dist"}
# Lost in the 2026-05 refactor; being restored or removed as its own change. Do not add to this list.
OPEN = {"enable_self_reflection", "self_reflection_min_length"}


def _read_in_python(keys: set[str]) -> set[str]:
    found: set[str] = set()
    for d in CODE_DIRS:
        for p in d.rglob("*.py"):
            if SKIP & set(p.relative_to(REPO).parts) or p.name == "config_schema.py":
                continue
            tree = ast.parse(p.read_text(encoding="utf-8-sig"))
            parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for n in ast.walk(tree):
                if not (isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in keys):
                    continue
                q = parent[n]
                if ((isinstance(q, ast.Call) and n in q.args)
                        or (isinstance(q, ast.Subscript) and isinstance(q.ctx, ast.Load))):
                    found.add(n.value)
    return found


def test_every_shipped_setting_is_read_somewhere():
    from config_schema import EDITABLE_SCHEMA

    example = json.loads((AGENT / "runtime_config.example.json").read_text(encoding="utf-8-sig"))
    keys = {k for k in example if not k.startswith("_")} | {str(r["key"]) for r in EDITABLE_SCHEMA}
    assert len(keys) > 300, "PROBE BROKEN"
    read = _read_in_python(keys)
    assert "aspect_lane_model_enabled" in read, "PROBE BROKEN"
    js = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in (AGENT / "ui").rglob("*.js"))
    unread = {k for k in keys - read if not re.search(rf"\b{k}\b", js)}
    assert unread - OPEN == set(), "settings that nothing reads: connect them or remove them"
    assert OPEN <= unread, "connected again: take it off OPEN"


def test_force_full_pipeline_skips_the_instant_reply(monkeypatch):
    import runtime_safety
    from services.agent.response_builder import quick_reply_for_trivial_turn

    for on in (False, True):
        monkeypatch.setattr(runtime_safety, "load_config", lambda on=on: {"force_full_pipeline": on})
        assert bool(quick_reply_for_trivial_turn("say exactly hello")) is not on


def test_planning_outcome_bias_can_be_switched_off(monkeypatch):
    import layla.memory.db as db
    from services.planning.planner import build_planning_bias_prompt

    monkeypatch.setattr(db, "get_recent_tool_outcome_failures", lambda n: [{"tool_name": "shell", "context": "x"}])
    assert "shell" in build_planning_bias_prompt("c", "morrigan", {}, goal="g")
    assert build_planning_bias_prompt("c", "morrigan", {"planning_outcome_bias_enabled": False}, goal="g") == ""
