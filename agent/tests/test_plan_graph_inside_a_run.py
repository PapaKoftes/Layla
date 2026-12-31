"""A plan graph executed inside an agent run (which holds the inference RLock) completes.

Live: every planned turn hung. The run's default serialize lock IS the inference RLock, held by the run's
thread for its whole duration; graph steps ran on pool threads and each model call waited for that lock while
the run waited for the steps.
"""
import sys
import threading
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

STEPS = [{"step": 1, "task": "a", "tools": []}, {"step": 2, "task": "b", "tools": []}]


def _run_graph_holding_the_lock(timeout_s: float) -> dict | None:
    from services.llm.llm_gateway import inference_lock
    from services.planning.coordinator import run_with_plan_graph

    lock = inference_lock({})

    def step_runner(step):
        with lock:  # what a model call does
            return {"step": step["step"], "result_status": "ok"}

    out = {}

    def outer():
        with lock:  # what an agent run holds for its whole duration
            out["r"] = run_with_plan_graph(plan_steps=STEPS, step_runner=step_runner,
                                           cfg={"coordinator_graph_execution_enabled": True})

    t = threading.Thread(target=outer, daemon=True)
    t.start()
    t.join(timeout_s)
    return out.get("r")


def test_steps_run_on_the_runs_own_thread_and_finish():
    r = _run_graph_holding_the_lock(15)
    assert r is not None, "plan graph deadlocked inside a run"
    assert r["ok"] and r["same_thread"] is True and len(r["results"]) == 2, r


def test_outside_a_run_steps_still_run_in_parallel():
    from services.planning.coordinator import run_with_plan_graph

    r = run_with_plan_graph(plan_steps=STEPS, step_runner=lambda s: {"step": s["step"]},
                            cfg={"coordinator_graph_execution_enabled": True})
    assert r["ok"] and r["same_thread"] is False and len(r["results"]) == 2, r
