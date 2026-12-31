"""Plugin SDK router (BL-239) — scaffold, validate, version-pin plugins."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

router = APIRouter(prefix="/plugins", tags=["plugins"])


class ScaffoldBody(BaseModel):
    name: str
    dest_dir: str = "plugins"
    description: str = ""
    author: str = ""
    version: str = "0.1.0"


class ValidateBody(BaseModel):
    manifest: dict[str, Any]


def _state(loaded: dict) -> dict:
    import runtime_safety

    return {"ok": True, "plugins": loaded["plugins"], "errors": loaded["errors"],
            "code_allowed": bool(runtime_safety.load_config().get("plugins_enabled"))}


@router.get("")
def list_plugins():
    """Every installed plugin, the ones switched off included, and what went wrong while loading."""
    import runtime_safety
    from services.skills.plugin_loader import current_plugins

    return _state(current_plugins(runtime_safety.load_config()))


def _reload() -> dict:
    import runtime_safety
    from services.skills.plugin_loader import load_plugins

    return _state(load_plugins(runtime_safety.load_config()))


@router.post("/reload")
def reload_plugins(request: Request):
    """Pick up added, changed and removed plugins without a restart. Local only: it can run plugin code."""
    from routers.automation import _require_local

    return _require_local(request) or _reload()


@router.put("/{plugin_id}/enabled")
def set_plugin_enabled(plugin_id: str, body: dict, request: Request):
    """Switch one plugin on or off: {"enabled": false}. Local only, like reload."""
    import runtime_safety
    from routers.automation import _require_local
    from services.skills.plugin_loader import current_plugins

    if (refused := _require_local(request)) is not None:
        return refused
    if not isinstance(body.get("enabled"), bool):
        return JSONResponse({"ok": False, "error": "enabled must be true or false"}, status_code=400)
    cfg = runtime_safety.load_config()
    if plugin_id not in {p["id"] for p in current_plugins(cfg)["plugins"]}:
        return JSONResponse({"ok": False, "error": f"unknown plugin: {plugin_id}"}, status_code=404)
    off = {str(p) for p in cfg.get("plugins_disabled") or []} - {plugin_id}
    off = off if body["enabled"] else off | {plugin_id}
    runtime_safety.save_config_keys({"plugins_disabled": sorted(off)}, editable_only=False, clamp=False)
    return _reload()


@router.get("/api-version")
def api_version():
    from services.skills.plugin_sdk import LAYLA_PLUGIN_API
    return {"layla_plugin_api": LAYLA_PLUGIN_API}


@router.post("/scaffold")
def scaffold(body: ScaffoldBody):
    from services.skills.plugin_sdk import scaffold_plugin
    return scaffold_plugin(
        body.name, body.dest_dir,
        description=body.description, author=body.author, version=body.version,
    )


@router.post("/validate")
def validate(body: ValidateBody):
    from services.skills.plugin_sdk import validate_manifest
    return validate_manifest(body.manifest)
