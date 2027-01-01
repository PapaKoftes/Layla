"""A model that keeps asking for a call that already ran gets one "use the result" block, then answers.

Live (Qwen2.5-Coder-7B in-process): it read config/settings.ini, then asked for the same read 10 more times, ~1 s
each, until the blocked-call backstop ended the turn as tool_limit."""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _harness(monkeypatch, tmp_path, decide):
    import agent_loop

    cfg = {
        "sandbox_root": str(tmp_path), "use_chroma": False, "knowledge_max_bytes": 0,
        "learnings_n": 0, "semantic_k": 0, "planning_enabled": False, "max_tool_calls": 10,
        "convo_turns": 0, "max_runtime_seconds": 20, "temperature": 0.0, "completion_max_tokens": 40,
        "telemetry_enabled": False, "performance_mode": "low", "decision_policy_enabled": False,
        "enable_cognitive_lens": False, "enable_lens_knowledge": False,
        "enable_behavioral_rhythm": False, "enable_ui_reflection": False,
        "enable_operational_guidance": False, "enable_personality_expression": False,
        "uncensored": False, "nsfw_allowed": False,
    }
    monkeypatch.setattr(agent_loop, "system_overloaded", lambda: False)
    monkeypatch.setattr(agent_loop.runtime_safety, "load_config", lambda: cfg)
    monkeypatch.setattr(agent_loop, "_get_effective_config", lambda bc: dict(bc))
    monkeypatch.setattr(agent_loop.runtime_safety, "load_identity", lambda: "")
    monkeypatch.setattr(agent_loop.runtime_safety, "load_personality", lambda: "")
    monkeypatch.setattr(agent_loop, "_llm_decision", decide)
    monkeypatch.setattr(agent_loop, "run_completion",
                        lambda *a, **k: {"choices": [{"message": {"content": "It is 18000."}}]})
    monkeypatch.setattr(agent_loop.orchestrator, "select_aspect",
                        lambda *a, **k: {"id": "morrigan", "name": "Morrigan"})
    monkeypatch.setattr(agent_loop.orchestrator, "should_deliberate", lambda *a, **k: False)
    monkeypatch.setattr(agent_loop, "_save_outcome_memory", lambda *a, **k: None)
    monkeypatch.setattr(agent_loop, "_semantic_recall", lambda *a, **k: "")
    monkeypatch.setattr(agent_loop, "_maybe_save_session_pattern_memory", lambda *a, **k: None)
    from layla.tools import sandbox_core

    sandbox_core._sandbox_cache.clear()
    try:
        result = agent_loop.autonomous_run(
            goal="refactor nothing; tell me max_spindle_rpm from settings.ini carefully",
            context="", workspace_root=str(tmp_path), allow_write=True, allow_run=False,
            conversation_history=[], aspect_id="", show_thinking=False,
        )
    finally:
        sandbox_core._sandbox_cache.clear()
    return None, result


def test_repeated_read_is_blocked_once_then_answered(monkeypatch, tmp_path):
    calls = {"n": 0}

    def same_read(*a, **k):
        calls["n"] += 1
        return {"action": "tool", "tool": "read_file", "args": {"path": "settings.ini"}, "thought": None,
                "objective_complete": False, "priority_level": "high"}

    _, result = _harness(monkeypatch, tmp_path, same_read)
    steps = [(s.get("action"), (s.get("result") or {}).get("reason") if isinstance(s.get("result"), dict) else None)
             for s in (result.get("steps") or [])]
    reads = [s for s in steps if s[0] == "read_file"]
    assert reads and reads[0][1] is None, f"PROBE BROKEN: the first read did not run: {steps}"
    blocked = [s for s in reads if s[1] == "tool_loop_detected"]
    assert len(blocked) == 1, f"expected one blocked repeat, got {len(blocked)}: {steps}"
    assert steps[-1][0] == "reason", steps
    assert result.get("status") == "finished", (result.get("status"), steps)
    assert calls["n"] <= 4, f"{calls['n']} decision calls: {steps}"


def test_two_empty_memory_searches_then_it_answers(monkeypatch, tmp_path):
    """Live (7B on llama-server, nothing saved): four reworded memory searches, every one empty, then a garbled
    reply. Memory does not change mid-turn, so after two empty searches the next one becomes the answer."""
    import agent_loop
    from layla.tools.registry import TOOLS

    queries = iter(["preferred editor", "editor preference", "which editor", "code editor", "ide", "vim or emacs"])

    def keep_searching(*a, **k):
        return {"action": "tool", "tool": "search_memories", "args": {"query": next(queries)}, "thought": None,
                "objective_complete": False, "priority_level": "high"}

    monkeypatch.setitem(TOOLS["search_memories"], "fn", lambda query="", n=8: {"ok": True, "memories": [], "count": 0})
    _, result = _harness(monkeypatch, tmp_path, keep_searching)
    acts = [s.get("action") for s in result.get("steps") or []]
    ran = [s for s in result.get("steps") or [] if s.get("action") == "search_memories"]
    assert ran and all((s.get("result") or {}).get("count") == 0 for s in ran), f"PROBE BROKEN: stub not used: {ran}"
    assert len(ran) == 2, acts
    assert acts[-1] == "reason" and result.get("status") == "finished", (result.get("status"), acts)
