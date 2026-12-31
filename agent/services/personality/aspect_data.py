"""Per-aspect data lives in personalities/<id>.json, and only there.

Code used to carry its own six-row tables (tool weights, TTS speed, model domain, learning type, TUI colour,
project focus...), so an added or swapped-in aspect had none of them and a renamed one kept stale values.
Every such value is now a key in the aspect's JSON, read through ``aspect_value``. Adding an aspect is one
JSON file (plus its knowledge pack); nothing in code lists aspects.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("layla")

_PERSONALITIES_DIR = Path(__file__).resolve().parent.parent.parent.parent / "personalities"


def _aspects() -> list[dict]:
    try:
        import orchestrator

        return _ordered([a for a in orchestrator._load_aspects() if isinstance(a, dict) and a.get("id")])
    except Exception as exc:  # install-time / minimal import: read the files directly
        logger.debug("aspect_data: orchestrator unavailable (%s); reading personalities/ directly", exc)
        return aspects_from_disk()


def aspects_from_disk(directory: Path | None = None) -> list[dict]:
    """Built-in aspects straight from personalities/*.json (no orchestrator import, for installers/scripts)."""
    out: list[dict] = []
    for f in sorted((directory or _PERSONALITIES_DIR).glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(d, dict) and d.get("id"):
            out.append(d)
    return _ordered(out)


def _ordered(aspects: list[dict]) -> list[dict]:
    """Display order: each aspect's JSON "order" (custom/unordered ones last), then id."""
    def key(a: dict):
        try:
            return (float(a.get("order")), str(a.get("id")))
        except (TypeError, ValueError):
            return (1e9, str(a.get("id")))

    return sorted(aspects, key=key)


def aspect_by_id(aspect_id: str) -> dict | None:
    aid = str(aspect_id or "").strip().lower()
    return next((a for a in _aspects() if str(a.get("id")).lower() == aid), None)


def aspect_value(aspect_id: str, *keys: str, default: Any = None) -> Any:
    """``aspect["k1"]["k2"]…`` for the aspect, or ``default`` when the aspect or any key is missing."""
    cur: Any = aspect_by_id(aspect_id)
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return default if cur is None else cur


def builtin_aspect_ids() -> list[str]:
    """Ids of the loaded built-in aspects (personalities/*.json), excluding operator-created custom ones."""
    return [str(a["id"]) for a in _aspects() if not a.get("custom")]


def aspect_names() -> list[str]:
    """Display names of the loaded aspects (built-in and custom)."""
    return [str(a.get("name") or a["id"]) for a in _aspects()]


def aspect_sigils() -> str:
    return "".join(
        str((a.get("deliberation_cue") or {}).get("sigil") or "")
        for a in _aspects()
        if isinstance(a.get("deliberation_cue"), dict)
    )


class BuiltinAspectIds:
    """Live view of the built-in aspect ids: ``in``, iteration and ``len`` re-read the loaded aspects, so a
    module-level ``ALL_ASPECTS = BuiltinAspectIds()`` follows hot-swaps instead of freezing at import."""

    def __contains__(self, item: object) -> bool:
        return str(item or "").lower() in {i.lower() for i in builtin_aspect_ids()}

    def __iter__(self):
        return iter(builtin_aspect_ids())

    def __len__(self) -> int:
        return len(builtin_aspect_ids())

    def __repr__(self) -> str:
        return f"BuiltinAspectIds({builtin_aspect_ids()!r})"
