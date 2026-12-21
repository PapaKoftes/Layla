"""A model that copies the prompt's tool-result line must not hand the operator a Python repr.

Live 2026-12-15 (jinx-20b): "List the files in the workspace using a tool, then name exactly one of them." was
answered "list_dir: [{'name': '.layla', 'type': 'dir'}, {'name': 'a_E6CFFB.txt', ... 'type': 'fil" - the prompt's
own data line, cut at the formatter's 300-character limit.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from tests.test_agent_loop import _minimal_cfg  # noqa: E402


def test_an_echoed_list_dir_line_becomes_a_readable_listing(monkeypatch, tmp_path):
    import agent_loop

    for n in ("alpha.txt", "beta.py", "gamma.md", "delta.csv", "epsilon.json", "zeta.toml", "eta.ini", "theta.log"):
        (tmp_path / n).write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    cfg = _minimal_cfg(str(tmp_path))
    from layla.tools import sandbox_core

    sandbox_core.set_effective_sandbox(None)  # a previous test's sandbox stays cached per thread for 2 s
    sandbox_core._sandbox_cache.clear()
    monkeypatch.setattr(agent_loop, "system_overloaded", lambda: False)
    monkeypatch.setattr(agent_loop.runtime_safety, "load_config", lambda *a, **k: cfg)
    monkeypatch.setattr(agent_loop.runtime_safety, "load_identity", lambda: "")
    monkeypatch.setattr(agent_loop.runtime_safety, "load_personality", lambda: "")
    decisions = iter([{"action": "tool", "tool": "list_dir", "args": {"path": "."}, "priority_level": "high"}])
    monkeypatch.setattr(agent_loop, "_llm_decision", lambda *a, **k: next(decisions, {"action": "reason",
                                                                                      "objective_complete": True}))
    echoed: list[str] = []

    def _echo_completion(prompt, *a, **k):
        # the model copies its prompt's tool-result line, exactly as jinx did
        line = next(ln for ln in prompt.splitlines() if ln.startswith("list_dir: "))
        echoed.append(line)
        return {"choices": [{"message": {"content": line}}]}

    monkeypatch.setattr(agent_loop, "run_completion", _echo_completion)
    monkeypatch.setattr(agent_loop.orchestrator, "select_aspect", lambda *a, **k: {"id": "morrigan", "name": "Morrigan"})
    monkeypatch.setattr(agent_loop.orchestrator, "should_deliberate", lambda *a, **k: False)
    monkeypatch.setattr(agent_loop, "_save_outcome_memory", lambda *a, **k: None)
    monkeypatch.setattr(agent_loop, "_semantic_recall", lambda *a, **k: "")
    monkeypatch.setattr(agent_loop, "_maybe_save_session_pattern_memory", lambda *a, **k: None)
    monkeypatch.setattr(agent_loop, "stream_reason", None, raising=False)

    result = agent_loop.autonomous_run(goal="List the files in the workspace using a tool, then name one.", context="",
                                       workspace_root=str(tmp_path), allow_write=False, allow_run=False,
                                       conversation_history=[], aspect_id="", show_thinking=False)
    assert echoed, "PROBE BROKEN: the model was never shown a list_dir result line to echo"
    # the prompt now carries the listing as names ("alpha.txt, sub/, ..."), so an echo of it is readable too
    assert "alpha.txt" in echoed[0] and "{'name'" not in echoed[0], f"the model was shown a raw repr: {echoed[0][:120]}"
    reasons = [st for st in result.get("steps") or [] if st.get("action") == "reason"]
    assert reasons, f"PROBE BROKEN: no reply step: {[st.get('action') for st in result.get('steps') or []]}"
    reply = str(reasons[-1].get("result") or "")
    assert "{'name'" not in reply, f"the operator got the raw tool repr: {reply[:200]}"
    assert "alpha.txt" in reply and "sub/" in reply, f"the readable listing lost the files: {reply[:300]}"
