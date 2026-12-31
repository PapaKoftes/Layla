"""Aspect metadata API (Layla v3).

Read-only endpoint to surface the enriched personality character sheets to the UI.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import orchestrator

router = APIRouter(tags=["aspects"])


def _everyone() -> list[dict]:
    off = orchestrator.disabled_aspects()
    return [{"id": a["id"], "name": a.get("name") or a["id"], "role": a.get("role") or "", "custom": bool(a.get("custom")),
             "enabled": str(a["id"]).lower() not in off} for a in orchestrator.load_every_aspect() if a.get("id")]


@router.get("/aspects")
def list_aspects():
    """Every aspect, including the ones switched off."""
    return {"ok": True, "aspects": _everyone()}


@router.put("/aspects/{aspect_id}/enabled")
def set_aspect_enabled(aspect_id: str, body: dict):
    """Switch an aspect on or off, effective from the next turn: {"enabled": false}."""
    import runtime_safety

    aid, on, rows = aspect_id.strip().lower(), body.get("enabled"), _everyone()
    if not isinstance(on, bool):
        return JSONResponse({"ok": False, "error": "enabled must be true or false"}, status_code=400)
    if aid not in {str(r["id"]).lower() for r in rows}:
        return JSONResponse({"ok": False, "error": f"unknown aspect: {aid}"}, status_code=404)
    off = {str(r["id"]).lower() for r in rows if not r["enabled"]}
    off = off - {aid} if on else off | {aid}
    if len(off) == len(rows):
        return JSONResponse({"ok": False, "error": "one aspect has to stay on"}, status_code=409)
    runtime_safety.save_config_keys({"aspects_disabled": sorted(off)}, editable_only=False, clamp=False)
    orchestrator.invalidate_aspects_cache()
    return {"ok": True, "aspects": _everyone()}


# Declared before /aspects/{aspect_id}, which would otherwise take "tool-locks" for an aspect.
@router.get("/aspects/tool-locks")
def get_tool_locks():
    """Which tools are reserved for which aspects, how many tools each lock covers, and what can be reserved."""
    import runtime_safety
    from layla.tools.registry import TOOLS
    from services.personality.character_creator import all_aspect_ids, load_aspect_profile
    from services.tools.aspect_locks import expand_lock, lock_choices

    cfg = runtime_safety.load_config()
    locks, off = cfg.get("aspect_tool_locks") or {}, [str(t) for t in cfg.get("tools_deny") or []]
    return {"ok": True, "locks": locks, "off": off, "tools": {t: len(expand_lock(t, TOOLS, cfg)) for t in (*locks, *off)},
            "choices": lock_choices(TOOLS, cfg),
            "aspects": [{"id": a, "name": load_aspect_profile(a).get("name") or a} for a in all_aspect_ids()]}


@router.put("/aspects/tool-locks")
def put_tool_locks(body: dict, request: Request):
    """Replace all locks: {"locks": {"generate_gcode": ["brigid"], "group:web": ["nyx", "eris"]}}.

    ``off`` (optional) replaces the list of tools and groups nobody may use (``tools_deny``).
    Local only: a remote caller must not switch a denied tool back on."""
    import runtime_safety
    from layla.tools.registry import TOOLS
    from routers.automation import _require_local
    from services.tools.aspect_locks import expand_lock

    if (refused := _require_local(request)) is not None:
        return refused
    raw = body.get("locks")
    if not isinstance(raw, dict):
        return JSONResponse({"ok": False, "error": "locks must be an object"}, status_code=400)
    cfg, known, locks, problems = runtime_safety.load_config(), {str(r["id"]).lower() for r in _everyone()}, {}, []
    for token, owners in raw.items():
        ids = [str(a).strip().lower() for a in (owners if isinstance(owners, list) else [owners]) if str(a).strip()]
        if not expand_lock(token, TOOLS, cfg):
            problems.append(f"{token}: no such tool, group or feature")
        elif not ids or set(ids) - known:
            problems.append(f"{token}: unknown aspect {', '.join(sorted(set(ids) - known)) or '(none given)'}")
        locks[token] = ids
    changes: dict = {"aspect_tool_locks": locks}
    if "off" in body:
        off = body["off"] if isinstance(body["off"], list) else [body["off"]]
        # One already in the list may name a tool of a plugin that is not loaded now; only a new one has to exist.
        had = set(cfg.get("tools_deny") or [])
        problems += [f"{t}: no such tool or group" for t in off
                     if not isinstance(t, str) or t.startswith("feature:") or (t not in had and not expand_lock(t, TOOLS, cfg))]
        changes["tools_deny"] = off
    if problems:
        return JSONResponse({"ok": False, "error": "; ".join(problems)}, status_code=400)
    runtime_safety.save_config_keys(changes, editable_only=False, clamp=False)
    return {"ok": True, "locks": locks, "off": changes.get("tools_deny", cfg.get("tools_deny") or [])}


@router.get("/aspects/{aspect_id}")
def get_aspect(aspect_id: str):
    aid = (aspect_id or "").strip().lower()
    if not aid:
        return JSONResponse({"ok": False, "error": "aspect_id required"}, status_code=400)
    try:
        aspects = orchestrator._load_aspects()
        a = next((x for x in aspects if (x.get("id") or "").strip().lower() == aid), None)
        if not a:
            return JSONResponse({"ok": False, "error": "unknown_aspect"}, status_code=404)
        # Return a safe subset (no system prompt injection text needed in the UI).
        out = {
            "ok": True,
            "aspect": {
                "id": a.get("id"),
                "name": a.get("name"),
                "title": a.get("title"),
                "role": a.get("role"),
                "voice": a.get("voice"),
                "traits": a.get("traits"),
                "archetype": a.get("archetype"),
                "tropes": a.get("tropes"),
                "tropes_expanded": a.get("tropes_expanded"),
                "epitaph": a.get("epitaph"),
                "lore_seed": a.get("lore_seed"),
                "motifs": a.get("motifs"),
                "background_pattern": a.get("background_pattern"),
                "signature_phrases": a.get("signature_phrases"),
                "quirks_seed": a.get("quirks_seed"),
                "growth_arc": a.get("growth_arc"),
                "relationships": a.get("relationships"),
                "failure_mode": a.get("failure_mode"),
                "failure_mode_expanded": a.get("failure_mode_expanded"),
                "voice_evolution": a.get("voice_evolution"),
                "color": a.get("color"),
                "icon_svg": a.get("icon_svg"),
                "decision_bias": a.get("decision_bias"),
                "earned_title": a.get("earned_title"),
                "nsfw_capable": a.get("nsfw_capable"),
                "will_refuse": a.get("will_refuse"),
                "can_refuse": a.get("can_refuse"),
            },
        }
        return JSONResponse(out)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)

