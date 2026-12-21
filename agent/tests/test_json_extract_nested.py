"""Model JSON with nested brackets is parsed whole (planner, plan templates, cognitive workspace, research).

A lazy regex ended at the first inner "]"/"}"; live, every model-written plan came back with zero steps and
could not be approved ("plan_validation_failed: no_steps").
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

PLAN = ('Here is the plan:\n```json\n[{"step": 1, "task": "Write the file", "tools": ["write_file"]}, '
        '{"step": 2, "task": "Read it back", "tools": ["read_file"]}]\n```')


def test_first_json_handles_nesting_fences_and_prose():
    from services.llm.json_extract import first_json

    assert [s["task"] for s in first_json(PLAN, "array")] == ["Write the file", "Read it back"]
    assert first_json('x {"approaches": [{"id": "A"}, {"id": "B"}]} y', "object") == {"approaches": [{"id": "A"}, {"id": "B"}]}
    assert first_json("[not json] then [1, [2, 3]]", "array") == [1, [2, 3]]
    assert first_json("no json here", "any") is None


def test_planner_returns_every_step_from_a_nested_model_reply(monkeypatch):
    import services.llm.llm_gateway as gw
    from services.planning import planner

    monkeypatch.setattr(gw, "run_completion", lambda *a, **k: {"choices": [{"message": {"content": PLAN}}]})
    monkeypatch.setattr("services.planning.plan_templates.match_skeleton_plan", lambda *a, **k: None)
    monkeypatch.setattr("services.planning.plan_templates.skeleton_with_open_slots", lambda *a, **k: None)
    steps = planner.create_plan("Create notes.txt containing hello, then read it back", cfg={})
    assert [s["task"] for s in steps] == ["Write the file", "Read it back"], steps
    assert steps[0]["tools"] == ["write_file"]
