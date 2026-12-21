"""Planning bias + recovery gates (North Star §6, §8)."""


def test_should_plan_replan_bypasses_length_gate():
    from services.planning.planner import should_plan

    cfg = {"planning_enabled": True, "max_plan_depth": 3}
    state = {"recovery_strategy": "replan"}
    assert should_plan("short", cfg, plan_depth=0, state=state) is True


def test_should_plan_without_replan_requires_length_and_keyword():
    from services.planning.planner import should_plan

    cfg = {"planning_enabled": True, "max_plan_depth": 3}
    assert should_plan("short", cfg, plan_depth=0, state=None) is False
    long_goal = "x" * 81 + " implement the feature with tests"
    assert should_plan(long_goal, cfg, plan_depth=0, state={}) is True


def test_block_repeated_mutating_under_retry_constrained():
    from services.infrastructure.failure_recovery import block_repeated_mutating_under_retry_constrained

    st = {
        "recovery_strategy": "retry_constrained",
        "consecutive_no_progress": 1,
        "last_tool_used": "write_file",
    }
    assert block_repeated_mutating_under_retry_constrained(st, "write_file") is True
    assert block_repeated_mutating_under_retry_constrained(st, "read_file") is False
    st2 = {**st, "consecutive_no_progress": 0}
    assert block_repeated_mutating_under_retry_constrained(st2, "write_file") is False
    st3 = {**st, "recovery_strategy": "replan"}
    assert block_repeated_mutating_under_retry_constrained(st3, "write_file") is False


def test_personality_planner_bias_nonempty_for_core_aspects():
    from services.planning.planner import personality_planner_bias

    assert "Morrigan" in personality_planner_bias("morrigan")
    assert "Nyx" in personality_planner_bias("nyx")
    assert "Lilith" in personality_planner_bias("lilith")


def test_build_planning_bias_includes_structured_outcome_fields():
    from services.planning.planner import build_planning_bias_prompt
    from shared_state import clear_last_outcome_evaluation, set_last_outcome_evaluation

    cid = "test-cid-struct-bias"
    clear_last_outcome_evaluation(cid)
    set_last_outcome_evaluation(
        cid,
        {
            "score": 0.4,
            "success": False,
            "issues": ["x"],
            "reason": "tool_failed",
            "improvement": "Verify path before write.",
            "confidence": 0.35,
            "cost_score": 0.12,
            "metrics": {"wall_time_seconds": 3.5, "tool_step_count": 2},
        },
    )
    try:
        text = build_planning_bias_prompt(cid, "morrigan", {})
        assert "tool_failed" in text or "reason" in text
        assert "Verify path" in text
        assert "confidence" in text.lower()
        assert "3.5" in text or "wall time" in text.lower()
    finally:
        clear_last_outcome_evaluation(cid)


def test_maybe_append_inline_state_aware_repetition():
    from services.infrastructure.initiative_inline import maybe_append_inline_suggestion

    cfg = {"inline_initiative_enabled": True}
    state = {
        "refused": False,
        "original_goal": "fix the handler",
        "steps": [
            {"action": "read_file", "result": {"ok": True}},
            {"action": "grep_code", "result": {"ok": True}},
            {"action": "grep_code", "result": {"ok": True}},
        ],
    }
    out = maybe_append_inline_suggestion("Done.", state, cfg)
    # The operator reads this line: advice about the model's own call pattern is not for them (live 2026-12-15:
    # "you used `list_dir` repeatedly - consider a helper script" ended an answer about a missing file).
    for agent_talk in ("repeatedly", "grep_code", "read_file", "checkpoint", "helper script"):
        assert agent_talk not in out.split("Done.", 1)[1], f"agent-facing advice shown to the operator: {out!r}"
    failed = {**state, "steps": state["steps"] + [{"action": "read_file", "result": {"ok": False, "error": "nope"}}]}
    out2 = maybe_append_inline_suggestion("Done.", failed, cfg)
    assert "failed" in out2, f"a failed step gets no caution for the operator: {out2!r}"
