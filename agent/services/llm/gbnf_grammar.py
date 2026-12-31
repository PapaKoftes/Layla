"""
gbnf_grammar.py — native GBNF constrained decoding for the agent decision JSON.

Constrained decoding via llama.cpp's own grammar sampler costs **zero extra
dependency**: llama-cpp-python compiles a GBNF string into a ``LlamaGrammar`` and the
sampler is then only allowed to emit tokens the grammar permits. Unlike a generic
JSON-schema constraint, a hand-built grammar can pin:

  * ``action``          -> {tool, reason, think, none}
  * ``priority_level``  -> {low, medium, high}
  * ``tool``            -> the *exact set of currently valid tool names* (∪ null)

so a small model physically cannot emit an unparseable decision or hallucinate a
tool that does not exist — the single biggest reliability failure on 3B/7B models.

The grammar *builder* is pure string manipulation with no ``llama_cpp`` import, so it
unit-tests without the inference engine; the tests compile the output with
``LlamaGrammar.from_string`` to prove it is well-formed GBNF. The *runner* imports
``llama_cpp`` lazily and returns ``None`` on any miss so callers fall through to the
existing outlines -> instructor -> plain-parse chain.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger("layla")

# Canonical, permissive JSON scaffolding. `string` uses `[^"\\] | "\\" .` rather than
# the strict escape set — for *generation* a permissive terminal is fine (the model
# rarely emits control chars) and it avoids GBNF hex-escape portability worries.
_JSON_SCAFFOLD = (
    'ws      ::= [ \\t\\n]*\n'
    'string  ::= "\\"" ( [^"\\\\] | "\\\\" . )* "\\""\n'
    'number  ::= "-"? ("0" | [1-9] [0-9]*) ("." [0-9]+)? ([eE] [-+]? [0-9]+)?\n'
    'boolean ::= "true" | "false"\n'
    'null    ::= "null"\n'
    'value   ::= object | array | string | number | boolean | null\n'
    'array   ::= "[" ws ( value (ws "," ws value)* )? ws "]"\n'
    'object  ::= "{" ws ( string ws ":" ws value (ws "," ws string ws ":" ws value)* )? ws "}"'
)

_ACTIONS = ("tool", "reason", "think", "none")
_PRIORITIES = ("low", "medium", "high")


def escape_gbnf_literal(s: str) -> str:
    """Escape a Python string for inclusion inside a GBNF double-quoted terminal."""
    out: list[str] = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
    return "".join(out)


def _json_string_terminal(s: str) -> str:
    """GBNF terminal that matches the JSON string literal "s" (quotes included).

    e.g. read_file -> the 4 source chars '"\\"read_file\\""', which as GBNF matches
    the 11 characters «"read_file»".
    """
    return '"\\"' + escape_gbnf_literal(s) + '\\""'


def _alternation(values: Iterable[str]) -> str:
    lits = [_json_string_terminal(v) for v in values]
    return " | ".join(lits)


def build_forced_tool_grammar(tool: str) -> str:
    """Grammar for exactly one call of ``tool`` with an args object (see services/agent/forced_tool.py)."""
    root = (
        'root ::= "{" ws "\\"action\\"" ws ":" ws "\\"tool\\"" ws "," ws "\\"tool\\"" ws ":" ws '
        + _json_string_terminal(tool)
        + ' ws "," ws "\\"args\\"" ws ":" ws object '
        '( ws "," ws "\\"priority_level\\"" ws ":" ws priority )? '
        '( ws "," ws "\\"objective_complete\\"" ws ":" ws boolean )? '
        'ws "}"'
    )
    return "\n".join([root, f"priority ::= {_alternation(_PRIORITIES)}", _JSON_SCAFFOLD])


def build_decision_grammar(valid_tools: Iterable[str] | None) -> str:
    """
    Build a GBNF grammar constraining output to one AgentDecision JSON object.

    ``action`` is required and first; every other key is optional but must appear in a
    fixed canonical order (a minor constraint small models handle well, and the
    downstream parser normalises regardless). ``tool`` is restricted to the deduped
    ``valid_tools`` plus ``null``; if ``valid_tools`` is empty it falls back to a free
    ``string`` so the grammar is always well-formed.
    """
    cleaned: list[str] = []
    seen: set[str] = set()
    for t in valid_tools or ():
        name = (t or "").strip()
        if name and name not in seen:
            seen.add(name)
            cleaned.append(name)

    tool_rule = (_alternation(cleaned) + " | null") if cleaned else "string"

    root = (
        'root ::= "{" ws '
        '"\\"action\\"" ws ":" ws action '
        '( ws "," ws "\\"tool\\"" ws ":" ws tool )? '
        '( ws "," ws "\\"args\\"" ws ":" ws object )? '
        # Bounded: the decision budget is 80 tokens, and an unbounded thought ran past it mid-string on
        # jinx-20b, so the truncated JSON failed to parse and the whole step was discarded.
        '( ws "," ws "\\"thought\\"" ws ":" ws shortstr )? '
        '( ws "," ws "\\"priority_level\\"" ws ":" ws priority )? '
        '( ws "," ws "\\"objective_complete\\"" ws ":" ws boolean )? '
        '( ws "," ws "\\"revised_objective\\"" ws ":" ws string )? '
        'ws "}"'
    )

    return "\n".join(
        [
            root,
            f"action ::= {_alternation(_ACTIONS)}",
            f"tool ::= {tool_rule}",
            f"priority ::= {_alternation(_PRIORITIES)}",
            'shortstr ::= "\\"" ( [^"\\\\] | "\\\\" . ){0,160} "\\""',
            _JSON_SCAFFOLD,
        ]
    ) + "\n"


# Room for a tool call's arguments (a patch, a script, a file body) once the tool itself is known.
ARGS_MAX_TOKENS = 1024
_CHOSEN_TOOL = re.compile(r'^\s*\{\s*"action"\s*:\s*"tool"\s*,\s*"tool"\s*:\s*"([^"\\]+)"')


def cut_off_tool_choice(text: str, valid_tools: Iterable[str]) -> str | None:
    """The tool named by a decision that did not parse, or None.

    The decision budget (80 tokens) is shared by the choice of tool and its arguments, so a freely chosen
    apply_patch / run_python / long shell call is cut off inside "args": the choice is made and readable, only the
    arguments are missing. The caller asks again for exactly that tool with ARGS_MAX_TOKENS. Call this only when
    parse_decision returned None: a decision that fits costs no second request.
    """
    m = _CHOSEN_TOOL.match(text or "")
    return m.group(1) if m and m.group(1) != "reason" and m.group(1) in valid_tools else None


def gbnf_decoding_available() -> bool:
    """True if llama.cpp's grammar sampler is importable (no model needed to check)."""
    try:
        from llama_cpp import LlamaGrammar  # noqa: F401

        return True
    except Exception:
        return False


def run_gbnf_agent_decision(
    llm: Any,
    prompt: str,
    *,
    max_tokens: int,
    temperature: float,
    valid_tools: frozenset[str],
    force_tool: str | None = None,
) -> dict | None:
    """
    Generate one agent decision under a GBNF grammar on a local llama.cpp model.

    Returns the normalised decision dict (via ``decision_schema.parse_decision``), or
    ``None`` if llama_cpp/grammar is unavailable or generation fails — so the caller
    falls through to the existing outlines/instructor/plain chain. ``force_tool`` (one of
    ``valid_tools``) constrains the output to a single call of that tool.
    """
    try:
        from llama_cpp import LlamaGrammar
    except Exception:
        return None

    try:
        if force_tool and force_tool in valid_tools:
            grammar_text = build_forced_tool_grammar(force_tool)
        else:
            grammar_text = build_decision_grammar(valid_tools)
        grammar = LlamaGrammar.from_string(grammar_text, verbose=False)
    except Exception as e:
        logger.debug("gbnf: grammar build/compile failed: %s", e)
        return None

    try:
        from services.llm.llm_gateway import inference_lock
        from services.llm.prompt_format import format_raw_prompt

        with inference_lock():
            out = llm.create_completion(
                format_raw_prompt(llm, prompt),
                max_tokens=max_tokens,
                temperature=temperature,
                grammar=grammar,
                stream=False,
            )
    except Exception as e:
        logger.debug("gbnf: constrained completion failed: %s", e)
        return None

    try:
        text = (out.get("choices") or [{}])[0].get("text") or ""
    except Exception:
        text = ""
    if not text.strip():
        return None

    try:
        from decision_schema import parse_decision

        decision = parse_decision(text, valid_tools)
    except Exception as e:
        logger.debug("gbnf: parse_decision failed: %s", e)
        return None
    if decision is None and max_tokens < ARGS_MAX_TOKENS and (chosen := cut_off_tool_choice(text, valid_tools)):
        # Ends after one retry: the second call already has the full budget.
        return run_gbnf_agent_decision(
            llm, prompt, max_tokens=ARGS_MAX_TOKENS, temperature=temperature, valid_tools=valid_tools,
            force_tool=chosen,
        )
    return decision


_grammar_refused: set[str] = set()


def run_remote_gbnf_agent_decision(
    cfg: dict,
    prompt: str,
    *,
    max_tokens: int,
    temperature: float,
    valid_tools: frozenset[str],
    force_tool: str | None = None,
) -> dict | None:
    """The same grammar-constrained decision as ``run_gbnf_agent_decision``, on a llama.cpp server.

    Live (2026-12-10, Qwen4 on llama-server): with ``llama_server_url`` set, decisions ran unconstrained and the
    forced write never fired, so "Create a file named w.txt ..." got "Want me to write it?" and no write. llama.cpp's
    server takes the GBNF text in the request (``grammar``). Any other server, or any miss, returns ``None`` and the
    caller falls through to its unconstrained chain, exactly as the local path does.
    """
    try:
        from services.llm.inference_router import is_llama_cpp_server, run_completion_openai_compatible

        if not is_llama_cpp_server(cfg):
            return None
        _url = (cfg.get("llama_server_url") or "").strip().rstrip("/")
        if _url in _grammar_refused:
            return None
        if force_tool and force_tool in valid_tools:
            grammar_text = build_forced_tool_grammar(force_tool)
        else:
            grammar_text = build_decision_grammar(valid_tools)
        from services.llm.llm_gateway import llm_serialize_lock

        out = run_completion_openai_compatible(
            cfg, prompt, max_tokens, temperature,
            float(cfg.get("top_p", 0.95)), float(cfg.get("repeat_penalty", 1.1)), max(1, int(cfg.get("top_k", 40))),
            [], False, 120, llm_serialize_lock,
            model_name=cfg.get("remote_model_name") or "layla",
            extra_body={"grammar": grammar_text},
        )
        text = ((out or {}).get("choices") or [{}])[0].get("message", {}).get("content") or ""
    except Exception as e:
        logger.debug("gbnf remote: constrained completion failed: %s", e)
        return None
    # A llama.cpp-compatible server that refuses request grammars (Basalt without --gbnf-grammar on answers 400):
    # stop sending them, once, and say how to turn them on, instead of a wasted request on every decision.
    # inference_router._request_failed_message: "The model server refused the request (HTTP 400): ..."
    if "refused the request (HTTP 400)" in text:
        _grammar_refused.add(_url)
        logger.warning("model server %s refused a request grammar (HTTP 400): tool decisions run unconstrained. "
                       "Basalt: start it with --gbnf-grammar on", _url)
        return None
    if not text.strip():
        return None
    try:
        from decision_schema import parse_decision

        decision = parse_decision(text, valid_tools)
    except Exception as e:
        logger.debug("gbnf remote: parse_decision failed: %s", e)
        return None
    if decision is None and max_tokens < ARGS_MAX_TOKENS and (chosen := cut_off_tool_choice(text, valid_tools)):
        # Ends after one retry: the second call already has the full budget.
        return run_remote_gbnf_agent_decision(
            cfg, prompt, max_tokens=ARGS_MAX_TOKENS, temperature=temperature, valid_tools=valid_tools,
            force_tool=chosen,
        )
    return decision


def run_remote_choice(cfg: dict, prompt: str, choices: list[str], *, max_items: int = 1,
                      timeout_seconds: float = 15) -> list[str] | None:
    """Let the model pick up to ``max_items`` of ``choices`` (it can write nothing else), best first.

    For a quick judgement before a turn, so it never waits for an engine that is still loading: ``None`` when no
    llama.cpp-compatible server is ready, or on any miss."""
    try:
        from services.llm.inference_router import is_llama_cpp_server, run_completion_openai_compatible

        if cfg.get("model_server_enabled"):
            from services.llm import model_server

            if model_server.status().get("status") != "ready":
                return None
        _url = (cfg.get("llama_server_url") or "").strip().rstrip("/")
        if not choices or _url in _grammar_refused or not is_llama_cpp_server(cfg):
            return None
        item = "item ::= " + " | ".join(json.dumps(c) for c in choices)
        root = "root ::= item" + ' ("," item)?' * (max_items - 1)
        from services.llm.llm_gateway import llm_serialize_lock

        out = run_completion_openai_compatible(
            cfg, prompt, 8 * max_items, 0.0, 1.0, 1.0, 1, [], False, timeout_seconds, llm_serialize_lock,
            model_name=cfg.get("remote_model_name") or "layla", extra_body={"grammar": root + "\n" + item},
        )
        text = ((out or {}).get("choices") or [{}])[0].get("message", {}).get("content") or ""
    except Exception as e:
        logger.debug("gbnf remote: choice failed: %s", e)
        return None
    picked = [p.strip() for p in text.strip().split(",")]
    if not all(p in choices for p in picked):  # an error text, or a server that ignored the grammar
        return None
    return list(dict.fromkeys(picked))


# ── operator-fact extraction grammar (BL-376) ───────────────────────────────
_SUBJECTS = ("user", "world", "none")
_MEM_TYPES = ("preference", "correction", "identity", "episodic")


def build_memory_grammar() -> str:
    """Build a GBNF grammar constraining output to one operator-fact JSON object.

    Mirrors build_decision_grammar: enum-pinned keys in a fixed canonical order. A 3B
    physically cannot emit a `subject` outside {user, world, none} nor invent a type —
    which is what makes the `subject != "user"` hard-reject *enforceable* rather than
    hopeful. All four keys are required: a partial object is a parse failure, not a
    default, because a defaulted `subject` would be a guess and guessing is the bug.
    """
    root = (
        'root ::= "{" ws '
        '"\\"subject\\"" ws ":" ws subject ws "," ws '
        '"\\"type\\"" ws ":" ws memtype ws "," ws '
        '"\\"fact\\"" ws ":" ws string ws "," ws '
        '"\\"durable\\"" ws ":" ws boolean '
        'ws "}"'
    )
    return "\n".join(
        [
            root,
            f"subject ::= {_alternation(_SUBJECTS)}",
            f"memtype ::= {_alternation(_MEM_TYPES)}",
            _JSON_SCAFFOLD,
        ]
    ) + "\n"


def run_gbnf_memory_extraction(
    llm: Any, prompt: str, *, max_tokens: int = 96, temperature: float = 0.0
) -> dict | None:
    """One grammar-constrained operator-fact extraction. ``None`` on ANY miss.

    There is deliberately no degraded path that returns unvalidated text: the caller
    MUST treat None as "extract nothing", never as "store the raw output". Storing
    unvalidated model output is precisely how the learnings table filled with docstrings.
    """
    try:
        from llama_cpp import LlamaGrammar
    except Exception:
        return None
    try:
        grammar = LlamaGrammar.from_string(build_memory_grammar(), verbose=False)
    except Exception as e:
        logger.debug("gbnf: memory grammar build/compile failed: %s", e)
        return None
    try:
        from services.llm.llm_gateway import inference_lock
        from services.llm.prompt_format import format_raw_prompt

        with inference_lock():
            out = llm.create_completion(
                format_raw_prompt(llm, prompt), max_tokens=max_tokens, temperature=temperature, grammar=grammar,
                stream=False,
            )
        text = (out.get("choices") or [{}])[0].get("text") or ""
    except Exception as e:
        logger.debug("gbnf: memory extraction failed: %s", e)
        return None
    if not text.strip():
        return None
    try:
        import json as _json

        v = _json.loads(text)
    except Exception:
        return None
    return v if isinstance(v, dict) else None
