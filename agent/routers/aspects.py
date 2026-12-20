"""Aspect metadata API (Layla v3).

Read-only endpoint to surface the enriched personality character sheets to the UI.
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

import orchestrator

router = APIRouter(tags=["aspects"])


# Declared before /aspects/{aspect_id}, which would otherwise take "tool-locks" for an aspect.
@router.get("/aspects/tool-locks")
def get_tool_locks():
    """Which tools are reserved for which aspects, how many tools each lock covers, and what can be reserved."""
    import runtime_safety
    from layla.tools.registry import TOOLS
    from services.personality.character_creator import all_aspect_ids, load_aspect_profile
    from services.tools.aspect_locks import expand_lock, lock_choices

    cfg = runtime_safety.load_config()
    locks = cfg.get("aspect_tool_locks") or {}
    return {"ok": True, "locks": locks, "tools": {t: len(expand_lock(t, TOOLS, cfg)) for t in locks},
            "choices": lock_choices(TOOLS, cfg),
            "aspects": [{"id": a, "name": load_aspect_profile(a).get("name") or a} for a in all_aspect_ids()]}


@router.put("/aspects/tool-locks")
def put_tool_locks(body: dict):
    """Replace all locks: {"locks": {"generate_gcode": ["brigid"], "group:web": ["nyx", "eris"]}}."""
    import runtime_safety
    from layla.tools.registry import TOOLS
    from services.personality.character_creator import all_aspect_ids
    from services.tools.aspect_locks import expand_lock

    raw = body.get("locks")
    if not isinstance(raw, dict):
        return JSONResponse({"ok": False, "error": "locks must be an object"}, status_code=400)
    cfg, known, locks, problems = runtime_safety.load_config(), set(all_aspect_ids()), {}, []
    for token, owners in raw.items():
        ids = [str(a).strip().lower() for a in (owners if isinstance(owners, list) else [owners]) if str(a).strip()]
        if not expand_lock(token, TOOLS, cfg):
            problems.append(f"{token}: no such tool, group or feature")
        elif not ids or set(ids) - known:
            problems.append(f"{token}: unknown aspect {', '.join(sorted(set(ids) - known)) or '(none given)'}")
        locks[token] = ids
    if problems:
        return JSONResponse({"ok": False, "error": "; ".join(problems)}, status_code=400)
    runtime_safety.save_config_keys({"aspect_tool_locks": locks}, editable_only=False, clamp=False)
    return {"ok": True, "locks": locks}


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

