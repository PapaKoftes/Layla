"""Second look at a finished answer (``enable_self_reflection``): one short model call that looks for factual errors.

A doubt is appended as a visible second look. The answer is never silently rewritten: when streaming, the operator
has already read it. Turns that used tools are skipped, because the reviewer does not see their results.

Off by default, by measurement (Qwen4 on Basalt, 2026-12-20): it caught 9 of 10 planted errors, but on 16 of Layla's
own answers it flagged 7, of which about 4 were useful, 2 were nitpicks and 1 was wrong. A stricter prompt and a
confirming second call were both worse. Hence opt-in, and worded as a second opinion.
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger("layla")

_PROMPT = (
    "Check the answer below for factual errors: wrong facts, numbers, units, or advice that would cause harm or "
    "data loss. Style, tone, opinions and missing detail are not errors.\n\n"
    "Question: {q}\n\nAnswer: {a}\n\n"
    "If nothing is clearly wrong, reply with exactly: OK\n"
    "If something is wrong, reply with: WRONG: followed by the corrected fact in one or two sentences.\nVerdict:"
)


def correction(goal: str, answer: str, cfg: dict[str, Any]) -> str:
    """The text to append ("\\n\\n**Second look** ..."), or "" when the answer stands or is not reviewed."""
    if not cfg.get("enable_self_reflection", False) or cfg.get("skip_self_reflection"):
        return ""
    try:
        min_len = int(cfg.get("self_reflection_min_length", 200))
    except (TypeError, ValueError):
        min_len = 200
    if len((answer or "").strip()) < min_len or "[Tool results so far]" in (goal or ""):
        return ""
    try:
        from services.llm.llm_gateway import run_completion
        from services.personality.lanes import split_directive

        question = split_directive(goal)[0].strip()
        out = run_completion(_PROMPT.format(q=question[:1200], a=answer.strip()[:4000]),
                             max_tokens=160, temperature=0.0, timeout_seconds=30)
        verdict = str(((out or {}).get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
    except Exception as e:
        logger.debug("self review skipped: %s", e)
        return ""
    m = re.match(r"WRONG\s*:\s*(\S.{14,})", verdict, re.DOTALL)
    return f"\n\n**Second look** (may itself be wrong): {' '.join(m.group(1).split())}" if m else ""
