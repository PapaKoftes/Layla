"""Plan steps run inside a run do not wait for the slot their own parent holds.

Live: once the planner returned real steps, "Run the shell command: git --version" hung the server forever:
the outer autonomous_run held the only run slot (max_active_runs=1) while its plan steps, on worker threads,
each waited in schedule_slot for that same slot.
"""
import sys
import threading
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _outer_with_one_nested_step(monkeypatch, nested_flag: bool, wait_s: float = 8.0) -> bool:
    import agent_loop
    from services.infrastructure import resource_manager as rm

    monkeypatch.setattr(agent_loop.runtime_safety, "load_config", lambda *a, **k: {"max_active_runs": 1})
    monkeypatch.setattr(rm, "_active_jobs", 0, raising=False)
    monkeypatch.setattr("services.infrastructure.pre_loop_setup.check_memory_command", lambda *a, **k: None)
    done = {}

    def _impl(goal, *a, **k):
        if goal != "outer":
            return {"status": "finished", "goal": goal}
        t = threading.Thread(target=lambda: done.setdefault(
            "step", agent_loop.autonomous_run("step", nested_plan_step=nested_flag)))
        t.start()
        t.join(wait_s)
        return {"status": "finished", "nested_finished": "step" in done}

    monkeypatch.setattr(agent_loop, "_autonomous_run_impl", _impl)
    return bool(agent_loop.autonomous_run("outer").get("nested_finished"))


def test_a_nested_plan_step_runs_while_its_parent_holds_the_slot(monkeypatch):
    assert _outer_with_one_nested_step(monkeypatch, nested_flag=True)


def test_probe_without_the_flag_the_step_really_waits_for_the_slot(monkeypatch):
    # Precondition: this is the deadlock shape. The step cannot finish while the outer run holds the slot.
    assert not _outer_with_one_nested_step(monkeypatch, nested_flag=False, wait_s=2.0), \
        "PROBE BROKEN: the slot no longer blocks a second run, so this test proves nothing"


def test_the_in_run_planning_block_marks_its_steps_nested():
    src = (AGENT_DIR / "services" / "agent" / "run_setup.py").read_text(encoding="utf-8")
    assert "nested_plan_step=True" in src
    from services.planning.planner import _AUTONOMOUS_KW_KEYS

    assert "nested_plan_step" in _AUTONOMOUS_KW_KEYS
