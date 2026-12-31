"""The prompt optimizer may add guidance around the operator's request; it must never drop any of it.

Live (Qwen4 on Basalt): "Summarize in 2 sentences: Layla runs locally. She uses a local model. ..." was rewritten to
"Research Summarize in 2 sentences: Layla runs locally. She and answer directly..." - the "research" template kept
only the first 8 words - and the reply was about the operator's running habits.
"""
import re

import pytest

from services.prompts import prompt_optimizer as po

MESSAGES = [
    "Summarize in 2 sentences: Layla runs locally. She uses a local model. Memory lives in SQLite. "
    "Every write needs approval. The UI is a web page.",
    "Explain what the function parse_gcode in file_ops does with arcs and why it rejects a missing feed rate",
    "Research the best chip load for a 6 mm two-flute carbide end mill cutting 6061 aluminium on a small router",
    "Refactor the calc module to remove the unused import and give the Shape class a real area method please",
]


@pytest.mark.parametrize("msg", MESSAGES)
def test_every_word_of_the_request_survives(monkeypatch, msg):
    monkeypatch.setattr(po, "_cfg", lambda: {"prompt_optimizer_enabled": True})
    out = po.optimize(msg, context={})
    assert out["tier"] >= 1, f"PROBE BROKEN: optimizer did not run: {out}"
    words = re.findall(r"\w+", msg)
    lost = [w for w in words if w not in out["optimized"]]
    assert not lost, f"intent={out['intent']} lost {lost}: {out['optimized'][:300]!r}"


def test_the_probe_reaches_a_template_that_rewrites():
    # Guard the guard: at least one message above must actually be restructured, or the test proves nothing.
    rewritten = [m for m in MESSAGES if po._structural_rewrite(m, po.classify_intent(m))]
    assert rewritten, "PROBE BROKEN: no message reached a structural template"
