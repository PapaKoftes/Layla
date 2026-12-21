"""Extract the first complete JSON array / object from model output (the one owner for this).

Callers used a lazy regex — re.search(r"\\[[\\s\\S]*?\\]") / r"\\{[\\s\\S]*?\\}" — which stops at the FIRST closing
bracket. Any nested value ends the match early: a plan like
    [{"step": 1, "task": "Write the file", "tools": ["write_file"]}, ...]
was cut at the end of the first "tools" list, json.loads failed, and the planner returned no steps — so every
model-written plan was empty and could never be approved (live). json.JSONDecoder.raw_decode parses exactly
one complete value from a start position, nested brackets and strings included.
"""
from __future__ import annotations

import json
from typing import Any

_DECODER = json.JSONDecoder()


def first_json(text: str, kind: str = "any") -> Any:
    """The first complete JSON value in ``text`` whose type matches ``kind`` ("array", "object" or "any").

    Code fences and surrounding prose are tolerated. Returns None when there is no such value.
    """
    s = text or ""
    starts = "[" if kind == "array" else "{" if kind == "object" else "[{"
    want = list if kind == "array" else dict if kind == "object" else (list, dict)
    i = 0
    while True:
        positions = [p for p in (s.find(c, i) for c in starts) if p != -1]
        if not positions:
            return None
        pos = min(positions)
        try:
            value, _end = _DECODER.raw_decode(s, pos)
        except ValueError:
            i = pos + 1
            continue
        if isinstance(value, want):
            return value
        i = pos + 1
