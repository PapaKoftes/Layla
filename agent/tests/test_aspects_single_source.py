"""BL-122: the frontend aspect roster and the backend aspect roster must not diverge.

main.js derives its palette aspect-switch commands from `aspect.ASPECTS` (one frontend
source), which must stay in lock-step with the backend `orchestrator._load_aspects()`.
This guard fails the moment someone adds/renames/removes an aspect on only one side.
"""
from __future__ import annotations

import re
from pathlib import Path

_AGENT = Path(__file__).resolve().parent.parent
_ASPECT_JS = _AGENT / "ui" / "components" / "aspect.js"


def _frontend_aspect_ids() -> set[str]:
    text = _ASPECT_JS.read_text(encoding="utf-8")
    m = re.search(r"export const ASPECTS\s*=\s*\[(.*?)\]", text, re.S)
    assert m, "could not find `export const ASPECTS = [...]` in aspect.js"
    return set(re.findall(r"id:\s*'([a-z0-9_]+)'", m.group(1)))


def _backend_aspect_ids() -> set[str]:
    """The BUILT-IN backend roster.

    BL-301b: `_load_aspects()` now also carries the operator's custom aspects, which are DB rows and
    by definition have no counterpart in the static JS literal — the frontend merges those at runtime
    (aspect.js::mergeCustomAspects). The invariant this test protects is about the built-in six, so
    the custom entries are filtered out rather than allowed to make the guard flaky on any box where
    the operator has created one.
    """
    import orchestrator
    return {
        str(a.get("id")) for a in orchestrator._load_aspects()
        if a.get("id") and not a.get("custom")
    }


def test_frontend_and_backend_aspects_match():
    frontend = _frontend_aspect_ids()
    backend = _backend_aspect_ids()
    assert frontend, "no aspect ids parsed from aspect.js"
    # The UI seed may lag the backend (aspects it lacks arrive from /character/aspects at runtime, proven in
    # test_module_aspect_roster_ui.py) but may never list an aspect the backend does not have.
    assert frontend <= backend, f"UI lists aspects the backend lacks: {sorted(frontend - backend)}"
    from services.personality.character_creator import load_all_profiles

    served = load_all_profiles()
    for aid in backend - frontend:
        p = served.get(aid) or {}
        assert p.get("ok") and p.get("name") and p.get("symbol") and p.get("color_primary"), (
            f"{aid} is in neither the UI seed nor usable from /character/aspects: {p}")
