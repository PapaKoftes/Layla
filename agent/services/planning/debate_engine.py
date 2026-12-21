# -*- coding: utf-8 -*-
"""
Multi-aspect deliberation engine.

Modes:
  SOLO     - current behavior (1 aspect, no change)
  DEBATE   - 2 aspects argue opposing positions, synthesize
  COUNCIL  - 3 aspects deliberate, weighted vote
  TRIBUNAL - every loaded aspect weighs in (expensive, rare)

Each mode follows a 3-phase pipeline:
  1. Independent generation - each aspect generates its response
  2. Cross-critique - each aspect evaluates the others' responses
  3. Synthesis - merge into a unified response with noted disagreements

Usage:
    from services.planning.debate_engine import run_deliberation

    result = run_deliberation(
        goal="Should I refactor or rewrite?",
        state={},
        cfg=runtime_safety.load_config(),
    )
    # result.final_response, result.mode, result.synthesis_notes, etc.
"""
from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

logger = logging.getLogger("layla")

# ---------------------------------------------------------------------------
# Aspect domains come from each aspect's lane (personalities/*.json, services/personality/lanes.py).
# There used to be a hardcoded six-aspect map here, so a seventh or swapped-in aspect could never sit on
# a council and the engine disagreed with routing about who owns what.
# ---------------------------------------------------------------------------


def _loaded_aspects() -> list[dict]:
    try:
        from orchestrator import _load_aspects

        return [a for a in _load_aspects() if a.get("id")]
    except Exception as exc:
        logger.debug("debate_engine: aspects unavailable: %s", exc)
        return []


def aspect_domains() -> dict[str, list[str]]:
    """{aspect_id: the fields she owns} for every loaded aspect with a lane."""
    from services.personality.lanes import lane

    return {a["id"]: list(lane(a).get("fields") or []) for a in _loaded_aspects() if lane(a)}


def all_aspect_ids() -> list[str]:
    return [a["id"] for a in _loaded_aspects()]

# ---------------------------------------------------------------------------
# Auto-trigger keyword patterns for mode detection
# ---------------------------------------------------------------------------

_DEBATE_TRIGGERS: list[str] = [
    "should i", "trade-off", "tradeoff", "compare", "pros and cons",
    "versus", " vs ", "which is better", "weigh",
    # The plainest ways a person asks for judgement were missing, so the most obvious deliberation
    # request in the language ("what do you think?") resolved to solo. orchestrator's own
    # deliberation regex already treats these as intent; the two paths disagreeing on what counts
    # as asking is why this feature looked dead even when switched on.
    "what do you think", "your opinion", "what would you do",
    "help me choose", "thoughts on", "any thoughts",
]

_COUNCIL_TRIGGERS: list[str] = [
    "ethical", "risky", "dangerous", "controversial", "help me decide",
    "moral", "dilemma", "concern", "sensitive", "harm",
]

_TRIBUNAL_TRIGGERS: list[str] = [
    "comprehensive review", "full analysis", "all perspectives",
    "every angle", "thorough assessment", "complete evaluation",
]

# ---------------------------------------------------------------------------
# Mode constants
# ---------------------------------------------------------------------------

MODE_SOLO = "solo"
MODE_DEBATE = "debate"
MODE_COUNCIL = "council"
MODE_TRIBUNAL = "tribunal"

_MODE_ASPECT_COUNTS = {
    MODE_SOLO: 1,
    MODE_DEBATE: 2,
    MODE_COUNCIL: 3,
    MODE_TRIBUNAL: 0,  # every loaded aspect
}

# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass
class DeliberationResult:
    """Structured output from a multi-aspect deliberation."""

    mode: str                                            # "solo" | "debate" | "council" | "tribunal"
    final_response: str                                  # Synthesized response
    aspect_responses: dict[str, str] = field(default_factory=dict)   # {aspect_id: response_text}
    critiques: dict[str, str] = field(default_factory=dict)          # {aspect_id: critique_text}
    participating_aspects: list[str] = field(default_factory=list)   # aspect IDs
    synthesis_notes: str = ""                             # Key agreements/disagreements
    aspect_models: dict[str, str] = field(default_factory=dict)      # {aspect_id: model tag ("" = default)}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def select_deliberation_mode(goal: str, state: dict, cfg: dict) -> str:
    """
    Auto-detect the best deliberation mode based on the goal text.

    Precedence: TRIBUNAL > COUNCIL > DEBATE > SOLO.
    Returns one of: "solo", "debate", "council", "tribunal".
    """
    if not goal:
        return MODE_SOLO

    gl = goal.lower()

    # Check tribunal triggers first (most expensive, highest bar)
    for trigger in _TRIBUNAL_TRIGGERS:
        if trigger in gl:
            return MODE_TRIBUNAL

    # Council triggers
    for trigger in _COUNCIL_TRIGGERS:
        if trigger in gl:
            return MODE_COUNCIL

    # Debate triggers
    for trigger in _DEBATE_TRIGGERS:
        if trigger in gl:
            return MODE_DEBATE

    # Fallback: use word count as a complexity heuristic
    word_count = len(gl.split())
    if word_count > 80:
        return MODE_COUNCIL
    if word_count > 40:
        return MODE_DEBATE

    return MODE_SOLO


def _executed_a_tool(state: dict | None) -> bool:
    """True when this turn already ran a tool, so its results must not be thrown away."""
    if not state:
        return False
    for step in (state.get("steps") or []):
        if not isinstance(step, dict):
            continue
        action = str(step.get("action") or step.get("tool") or "").strip().lower()
        if action and action not in ("reason", "think", "none", "objective_complete"):
            return True
    return False


def should_auto_deliberate(goal: str, state: dict | None, cfg: dict | None = None) -> str:
    """Resolve what a ``deliberation_mode == "auto"`` turn should ACTUALLY do.

    Returns a concrete mode: "solo" | "debate" | "council" | "tribunal".

    WHY THIS EXISTS. "auto" is the schema default, yet both callers pinned it solo-equivalent, so
    the shipped default was single-voice no matter what the schema said. The pin was correct at the
    time: the previous behaviour escalated every non-solo turn, and this module dispatches no tools
    and consults no approval gate (there is not one "tool" reference in it), so a turn routed here
    silently lost tool capability AND the approval floor. Pinning it was the stop-gap; this is the
    decision it was waiting on.

    Escalate only when deliberating is both USEFUL and SAFE:

    * useful — the goal explicitly asks for judgement (an intent trigger). Length is NOT used:
      ``select_deliberation_mode`` falls back to word count, which fires on any long factual
      question, and "explain this 90-word error" is not a request for six opinions.
    * safe — the turn executed no tools. With no tool results in hand, replacing the answer path
      costs nothing. On a turn that DID use tools, a synthesized answer would silently drop what
      those tools found, so it stays solo.
    """
    if _executed_a_tool(state):
        return MODE_SOLO
    # The lanes already routed this turn (a one-call council, or the out-of-lane contract): the multi-call
    # engine must not answer it a second way.
    from services.personality.lanes import single_field, split_directive

    if split_directive(goal or "")[1]:
        return MODE_SOLO
    gl = (goal or "").lower().strip()
    if not gl:
        return MODE_SOLO
    for trigger in _TRIBUNAL_TRIGGERS:
        if trigger in gl:
            return MODE_TRIBUNAL
    for trigger in _COUNCIL_TRIGGERS:
        if trigger in gl:
            return MODE_COUNCIL
    for trigger in _DEBATE_TRIGGERS:
        if trigger in gl:
            # "Should I use a dataclass or a dict?" is one expert's question. Five model calls of debate took 9 s
            # to say what she says in 2.
            from services.prompts.prompt_optimizer import strip_enrichment_prefix

            said = strip_enrichment_prefix(goal).split("\n\n[Tool results so far]", 1)[0]
            return MODE_SOLO if single_field(said, _loaded_aspects(), cfg or {}) else MODE_DEBATE
    return MODE_SOLO


def select_aspects_for_task(
    goal: str,
    mode: str,
    cfg: dict,
    *,
    exclude: list[str] | None = None,
) -> list[str]:
    """
    Pick the aspects whose lanes the goal falls in: the owners of the fields it touches, best match first.

    2 for debate, 3 for council, every loaded aspect for tribunal. Seats left after the owners go to the
    remaining aspects in a stable order. Solo is the default aspect. Synthesis speaks as Layla, so no
    aspect is forced onto the panel.
    """
    from services.personality.lanes import lane_score

    exclude_set = set(exclude or [])
    aspects = [a for a in _loaded_aspects() if a["id"] not in exclude_set]
    if mode == MODE_TRIBUNAL:
        return [a["id"] for a in aspects]
    n = _MODE_ASPECT_COUNTS.get(mode, 1)
    if n <= 1 or not aspects:
        try:
            from orchestrator import _default_aspect

            return [_default_aspect().get("id") or "morrigan"]
        except Exception:
            return ["morrigan"]
    # Owners first (best lane match). Spare seats go to the second-opinion aspects, in the order their JSON
    # "council_fill_priority" gives (lower first), so a one-owner question gets a critic, not whoever sorts first.
    def _fill(a: dict) -> float:
        try:
            return float(a.get("council_fill_priority"))
        except (TypeError, ValueError):
            return 1e9

    scored = sorted(aspects, key=lambda a: (-lane_score(a, goal or ""), _fill(a), a["id"]))
    return [a["id"] for a in scored[:n]]


def _get_max_workers(cfg: dict) -> int:
    """Return the max parallel LLM workers from config, default 3."""
    try:
        return max(1, int(cfg.get("debate_max_workers", 3)))
    except (TypeError, ValueError):
        return 3


def _parallel_llm_calls(
    callables: list[tuple],
    max_workers: int = 3,
) -> list:
    """Run multiple LLM calls in parallel using ThreadPoolExecutor.

    *callables* is a list of ``(fn, args_tuple, kwargs_dict)`` triples.
    Returns results in the **same order** as the input list.
    Falls back to sequential execution when *max_workers* <= 1.
    """
    if max_workers <= 1:
        # Sequential fallback
        results = []
        for fn, args, kwargs in callables:
            try:
                results.append(fn(*args, **kwargs))
            except Exception as e:
                results.append({"error": str(e)})
        return results

    results: list = [None] * len(callables)
    pool = ThreadPoolExecutor(max_workers=max_workers)
    try:
        futures = {
            pool.submit(fn, *args, **kwargs): idx
            for idx, (fn, args, kwargs) in enumerate(callables)
        }
        try:
            for f in as_completed(futures, timeout=55):
                idx = futures[f]
                try:
                    results[idx] = f.result(timeout=10)
                except Exception as e:
                    logger.warning("debate_engine: parallel call %d failed: %s", idx, e)
                    results[idx] = {"error": str(e)}
        except TimeoutError:
            logger.warning("debate_engine: parallel calls timed out after 55s")
            for f in futures:
                f.cancel()
    finally:
        # shutdown(wait=False) so we don't block if threads are stuck in native code
        pool.shutdown(wait=False, cancel_futures=True)
    return results


def run_deliberation(
    goal: str,
    state: dict,
    cfg: dict,
    *,
    mode: str = "auto",
    aspects: list[str] | None = None,
) -> DeliberationResult:
    """
    Main entry point for multi-aspect deliberation.

    Args:
        goal:     The user's request / question.
        state:    Current agent state dict.
        cfg:      Runtime config dict.
        mode:     "auto" to auto-detect, or explicit "solo"|"debate"|"council"|"tribunal".
        aspects:  Explicit aspect list override (None = auto-select).

    Returns:
        DeliberationResult with the synthesized response and metadata.
    """
    # The lane/council directive is a contract for a single reply, not part of the question.
    from services.personality.lanes import split_directive

    goal = split_directive(goal)[0]
    # Phase 0: determine mode
    if mode == "auto":
        mode = select_deliberation_mode(goal, state, cfg)

    if mode == MODE_SOLO:
        # Solo mode: single aspect, no pipeline
        aspect_id = (aspects or select_aspects_for_task(goal, MODE_SOLO, cfg))[0]
        text = _generate_aspect_response(goal, aspect_id, state, cfg)
        return DeliberationResult(
            mode=MODE_SOLO,
            final_response=text,
            aspect_responses={aspect_id: text},
            critiques={},
            participating_aspects=[aspect_id],
            synthesis_notes="",
            aspect_models={aspect_id: _aspect_model_override(aspect_id, cfg) or ""},
        )

    # Phase 0b: select participating aspects
    if aspects is None:
        aspects = select_aspects_for_task(goal, mode, cfg)

    # Phase 1: Independent generation (parallel)
    max_workers = _get_max_workers(cfg)
    phase1_calls = [
        (_generate_aspect_response, (goal, aid, state, cfg), {})
        for aid in aspects
    ]
    phase1_results = _parallel_llm_calls(phase1_calls, max_workers=max_workers)

    aspect_responses: dict[str, str] = {}
    for aid, result in zip(aspects, phase1_results):
        if isinstance(result, dict) and "error" in result:
            logger.warning("debate_engine: aspect %s generation failed: %s", aid, result["error"])
            aspect_responses[aid] = f"[{aid} was unable to respond]"
        elif isinstance(result, str):
            aspect_responses[aid] = result
        else:
            aspect_responses[aid] = str(result) if result else f"[{aid} was unable to respond]"

    # Phase 2: Cross-critique (parallel — requires Phase 1 results)
    phase2_calls = [
        (_generate_critiques, (goal, aspect_responses, aid, state, cfg), {})
        for aid in aspects
    ]
    phase2_results = _parallel_llm_calls(phase2_calls, max_workers=max_workers)

    critiques: dict[str, str] = {}
    for aid, result in zip(aspects, phase2_results):
        if isinstance(result, dict) and "error" in result:
            logger.warning("debate_engine: aspect %s critique failed: %s", aid, result["error"])
            critiques[aid] = ""
        elif isinstance(result, str):
            critiques[aid] = result
        else:
            critiques[aid] = ""

    # Phase 3: Synthesis
    try:
        final_response, synthesis_notes = _synthesize(
            goal, aspect_responses, critiques, state, cfg,
        )
    except Exception as exc:
        logger.warning("debate_engine: synthesis failed: %s", exc)
        # Fallback: surface the PRIMARY aspect's answer as the single reply voice. The other aspects'
        # responses are still returned via aspect_responses (the thinking-panel / debate transcript
        # trace), so nothing is lost. Previously this STITCHED "Morrigan: r1\n\nNyx: r2\n\n…" into the
        # bubble; the reply cleaner strips only the LEADING label, so the interior "Nyx:"/"Echo:" name
        # tags leaked verbatim into the visible reply (the "reads as ~N stitched answers" bleed).
        valid_items = [(aid, r) for aid, r in aspect_responses.items() if r and "unable to respond" not in r.lower()]
        if valid_items:
            _win_aid, final_response = valid_items[0]
            # Drop the WINNING aspect from the trace so the debate transcript doesn't re-render the exact
            # text now shown in the reply bubble (a cosmetic double-render on the synthesis-failure path).
            aspect_responses = {aid: r for aid, r in aspect_responses.items() if aid != _win_aid}
        else:
            final_response = "All aspects were unable to respond just now — try again."
        # Leave synthesis_notes EMPTY on failure — the UI renders any non-empty synthesis_notes as prose
        # in the transcript's Synthesis panel, so the old internal "synthesis_failed" sentinel leaked to the
        # user verbatim. The mode badge + per-aspect cards already convey the state; nothing reads the flag.
        synthesis_notes = ""

    return DeliberationResult(
        mode=mode,
        final_response=final_response,
        aspect_responses=aspect_responses,
        critiques=critiques,
        participating_aspects=list(aspects),
        synthesis_notes=synthesis_notes,
        aspect_models={aid: (_aspect_model_override(aid, cfg) or "") for aid in aspects},
    )


# ---------------------------------------------------------------------------
# Internal: LLM call helpers
# ---------------------------------------------------------------------------


def _extract_text(result: dict | str) -> str:
    """Extract text content from run_completion result, then apply the SHARED reply-cleaning floor.

    The /debate engine (and its /debate router + debate.js UI) is a separate surface from /agent and
    previously returned raw model text — so a leaked leading speaker label ("Layla:"/"Morrigan:") or
    a hallucinated "User: …" next-turn continuation reached the caller verbatim. Cleaning here covers
    final_response, every aspect_responses[aid], and every critiques[aid] in one place."""
    if isinstance(result, str):
        text = result
    elif isinstance(result, dict):
        choices = result.get("choices") or [{}]
        first = choices[0] if choices else {}
        msg = first.get("message") or {}
        text = msg.get("content") or first.get("text") or ""
    else:
        return ""
    text = (text or "").strip()
    if not text:
        return ""
    try:
        from services.agent.response_builder import strip_junk_from_reply, truncate_at_next_user_turn
        # Order is LOAD-BEARING and must match every /agent site (routers/agent.py:1435):
        # strip_junk FIRST peels the leading scaffold/persona marker so truncate can then SEE and cut the
        # exposed role-play "User:"/"Assistant:" turn (and re-strip the label the cut exposes). The inverse
        # order left "[⚔ MORRIGAN] User: …" leaking (truncate can't cut a "User:" masked by the "]" prefix,
        # then strip peels the bracket and has no role-play-turn rule) — response_builder.py:254-256.
        _stripped = strip_junk_from_reply(text)
        cleaned = truncate_at_next_user_turn(_stripped)
        if cleaned.strip():
            return cleaned
        # cleaned is empty. Keep the raw only as a genuine anti-nuke fallback — but when the emptiness came
        # from removing a leading fake role-play turn ("[scaffold] User: …"), returning raw would re-leak
        # the exact turn we just cut, so resolve it to "" (no fallback), matching the /agent path.
        if re.match(r"^\s*(?:User|Human|You|Assistant|Bot|AI)\s*:", _stripped, re.IGNORECASE):
            return ""
        return text
    except Exception:
        return text


def _load_aspect_personality(aspect_id: str) -> dict:
    """Load personality dict for an aspect, with fallback."""
    try:
        from orchestrator import _load_aspects
        aspects = _load_aspects()
        for a in aspects:
            if a.get("id") == aspect_id:
                return a
    except Exception as exc:
        logger.debug("debate_engine: failed to load personality for %s: %s", aspect_id, exc)
    return {"id": aspect_id, "name": aspect_id.capitalize(), "role": "", "voice": ""}


def _build_aspect_system_prompt(aspect: dict) -> str:
    """Build a short system prompt from the aspect personality."""
    name = aspect.get("name", aspect.get("id", "Layla"))
    role = aspect.get("role", "")
    voice = aspect.get("voice", "")
    addition = aspect.get("systemPromptAddition", "")

    parts = [f"You are {name}, an aspect of Layla."]
    if role:
        parts.append(f"Role: {role}")
    if voice:
        parts.append(f"Voice: {voice}")
    if addition:
        parts.append(addition[:500])
    return "\n".join(parts)


def _get_completion_params(cfg: dict) -> dict:
    """Extract LLM parameters from config with debate-appropriate defaults."""
    return {
        "max_tokens": int(cfg.get("debate_max_tokens", 800)),
        "temperature": float(cfg.get("debate_temperature", 0.7)),
        "stream": False,
    }


def _aspect_model_override(aspect_id: str, cfg: dict) -> str | None:
    """Model override configured for this aspect in the council, or None.

    Configured via runtime_config "council_aspect_models": aspect_id -> model tag
    ("coding"/"reasoning"/"chat") or a GGUF filename. Empty/absent => default model.
    This is what makes the council a heterogeneous panel of models.
    """
    mapping = cfg.get("council_aspect_models")
    if not isinstance(mapping, dict):
        return None
    val = mapping.get(str(aspect_id).lower())
    val = str(val).strip() if val else ""
    return val or None


def _run_aspect_completion(aspect_id: str, cfg: dict, prompt: str, params: dict):
    """run_completion with this aspect's model override applied for the call.

    The override is a ContextVar and aspects run in pooled (reused) threads, so we
    capture and restore the prior value to avoid leaking one aspect's model into the
    next call on the same worker thread.
    """
    from services.llm.llm_gateway import get_model_override, run_completion, set_model_override
    override = _aspect_model_override(aspect_id, cfg)
    if not override:
        return run_completion(prompt, **params)
    prev = get_model_override()
    set_model_override(override)
    try:
        return run_completion(prompt, **params)
    finally:
        set_model_override(prev)


def _generate_aspect_response(
    goal: str,
    aspect_id: str,
    state: dict,
    cfg: dict,
) -> str:
    """
    Phase 1: Generate a single aspect's independent response to the goal.
    """
    from services.llm.llm_gateway import run_completion

    aspect = _load_aspect_personality(aspect_id)
    sys_prompt = _build_aspect_system_prompt(aspect)
    name = aspect.get("name", aspect_id.capitalize())

    prompt = (
        f"{sys_prompt}\n\n"
        f"The user asks: {goal}\n\n"
        f"Respond as {name}. Give your perspective on this question. "
        f"Be direct, stay in character, and focus on your area of expertise.\n"
        f"{name}:"
    )

    params = _get_completion_params(cfg)
    result = _run_aspect_completion(aspect_id, cfg, prompt, params)
    return _extract_text(result)


def _generate_critiques(
    goal: str,
    responses: dict[str, str],
    aspect_id: str,
    state: dict,
    cfg: dict,
) -> str:
    """
    Phase 2: An aspect critiques the other aspects' responses.

    Each aspect reads what the others said and provides constructive critique,
    identifying strengths, weaknesses, and blind spots.
    """
    from services.llm.llm_gateway import run_completion

    aspect = _load_aspect_personality(aspect_id)
    name = aspect.get("name", aspect_id.capitalize())

    # Build the other responses block
    others_block = ""
    for other_id, resp in responses.items():
        if other_id == aspect_id:
            continue
        other_aspect = _load_aspect_personality(other_id)
        other_name = other_aspect.get("name", other_id.capitalize())
        # Truncate long responses for the critique prompt
        truncated = resp[:600] if len(resp) > 600 else resp
        others_block += f"\n[{other_name}]: {truncated}\n"

    if not others_block.strip():
        return ""

    sys_prompt = _build_aspect_system_prompt(aspect)
    prompt = (
        f"{sys_prompt}\n\n"
        f"User question: {goal}\n\n"
        f"Other aspects have responded:\n{others_block}\n"
        f"As {name}, briefly critique these responses. "
        f"What did they get right? What are they missing? "
        f"What blind spots or risks do you see? Be constructive but honest. "
        f"Keep your critique to 2-4 sentences.\n"
        f"{name}'s critique:"
    )

    params = _get_completion_params(cfg)
    params["max_tokens"] = min(params["max_tokens"], 400)  # critiques should be shorter
    result = _run_aspect_completion(aspect_id, cfg, prompt, params)
    return _extract_text(result)


def _synthesize(
    goal: str,
    responses: dict[str, str],
    critiques: dict[str, str],
    state: dict,
    cfg: dict,
) -> tuple[str, str]:
    """
    Phase 3: Merge all aspect responses and critiques into a unified response.

    Returns (final_response, synthesis_notes).
    Morrigan leads the synthesis by default (implementation authority).
    """
    from services.llm.llm_gateway import run_completion

    # Build the full deliberation transcript
    responses_block = ""
    for aid, resp in responses.items():
        aspect = _load_aspect_personality(aid)
        name = aspect.get("name", aid.capitalize())
        truncated = resp[:800] if len(resp) > 800 else resp
        responses_block += f"\n[{name}]: {truncated}\n"

    critiques_block = ""
    for aid, crit in critiques.items():
        if not crit.strip():
            continue
        aspect = _load_aspect_personality(aid)
        name = aspect.get("name", aid.capitalize())
        critiques_block += f"\n[{name}'s critique]: {crit[:400]}\n"

    prompt = (
        "You are Layla. Multiple aspects of your consciousness have deliberated on a question.\n\n"
        f"User question: {goal}\n\n"
        f"Aspect responses:\n{responses_block}\n"
    )
    if critiques_block.strip():
        prompt += f"Cross-critiques:\n{critiques_block}\n"

    prompt += (
        "Now synthesize these perspectives into one unified response for the user.\n"
        "Rules:\n"
        "- Lead with the strongest consensus point.\n"
        "- Note any significant disagreements transparently.\n"
        "- If aspects raised valid risks or concerns, acknowledge them.\n"
        "- Write as Layla (unified voice), not as individual aspects.\n"
        "- Be direct and actionable.\n\n"
        "After your response, on a new line starting with 'SYNTHESIS_NOTES:', "
        "briefly list key agreements and disagreements between aspects (1-3 bullet points).\n\n"
        "Layla:"
    )

    params = _get_completion_params(cfg)
    params["max_tokens"] = int(cfg.get("debate_synthesis_max_tokens", 1200))
    result = run_completion(prompt, **params)
    raw = _extract_text(result)

    # Split out synthesis notes if present
    final_response = raw
    synthesis_notes = ""

    # Whitespace-boundary + accept the marker's case/spacing DRIFT (a weak model emits "SYNTHESIS_NOTES:",
    # "Synthesis Notes:", "Synthesis_Notes:", "SYNTHESIS NOTES:") while still rejecting an in-prose
    # ALL-LOWERCASE "synthesis notes:" (a reply ABOUT writing notes) — so the header word must be UPPER
    # or Title case, never lowercase. NOT strictly line-anchored: the reply cleaner collapses the marker's
    # preceding newline into a space before this split runs. The empty-answer fallback covers notes-first.
    notes_match = re.search(r"(?:^|\s)(?:SYNTHESIS|Synthesis)[ _]?(?:NOTES|Notes)\s*:\s*(.+)", raw, re.DOTALL)
    if notes_match:
        synthesis_notes = notes_match.group(1).strip()
        _fr = raw[:notes_match.start()].strip()
        # Empty answer before the marker (notes-first / notes-only) — keep the whole raw rather than
        # silently stranding the real answer in the never-rendered notes field.
        final_response = _fr if _fr else raw.strip()

    return final_response, synthesis_notes
