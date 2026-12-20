"""Aspect locks: tools that only certain aspects may use (config ``aspect_tool_locks``).

``{"generate_gcode": ["brigid"], "group:web": ["nyx", "eris"], "feature:vision": ["brigid"]}``. A key is a tool name,
a glob, a ``group:*`` as in tools_deny, or a ``feature:<id>``. A tool under several locks needs an aspect that is on all
of them. Empty by default: every aspect may use every tool.
"""
from __future__ import annotations

from typing import Any


def expand_lock(token: str, tools: dict[str, Any], cfg: dict[str, Any]) -> frozenset[str]:
    """The registered tools a lock key covers."""
    from services.tools.tool_policy import (
        _apply_custom_groups,
        _build_default_merged_groups,
        _expand_allow_deny_tokens,
    )

    if token.startswith("feature:"):
        return frozenset(n for n, m in tools.items() if isinstance(m, dict) and m.get("feature") == token[8:])
    names = set(tools)
    groups = _apply_custom_groups(cfg, _build_default_merged_groups(names, tools))
    return frozenset(_expand_allow_deny_tokens([token], names, tools, groups))


def lock_choices(tools: dict[str, Any], cfg: dict[str, Any]) -> list[str]:
    """Every key that covers something: groups, then features, then single tools."""
    from services.tools.tool_policy import _apply_custom_groups, _build_default_merged_groups

    groups = _apply_custom_groups(cfg, _build_default_merged_groups(set(tools), tools))
    features = {f"feature:{m['feature']}" for m in tools.values() if isinstance(m, dict) and m.get("feature")}
    return [t for t in (*sorted(groups), *sorted(features)) if expand_lock(t, tools, cfg)] + sorted(tools)


def _owners(value: Any) -> list[str]:
    value = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return [str(a).strip().lower() for a in value if str(a).strip()]


def locked_tools(aspect_id: str, tools: dict[str, Any], cfg: dict[str, Any]) -> dict[str, list[str]]:
    """{tool: aspects it is reserved for} for every tool this aspect may not use."""
    locks = cfg.get("aspect_tool_locks")
    if not isinstance(locks, dict):
        return {}
    aid = (aspect_id or "").strip().lower()
    out: dict[str, list[str]] = {}
    for token, value in locks.items():
        owners = _owners(value)
        if owners and aid not in owners:
            out.update(dict.fromkeys(expand_lock(str(token).strip(), tools, cfg), owners))
    return out


def lock_refusal(tool: str, state: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any] | None:
    """The step result when the answering aspect may not use ``tool``, else None."""
    if not cfg.get("aspect_tool_locks"):
        return None
    from layla.tools.registry import TOOLS

    owners = locked_tools(str(state.get("aspect") or ""), TOOLS, cfg).get(tool)
    if not owners:
        return None
    who = " or ".join(owners)
    return {"ok": False, "reason": "aspect_locked",
            "message": f"{tool} is reserved for {who}. Say so, and offer to switch to {who}."}
