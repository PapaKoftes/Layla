"""Aspect locks: tools that only certain aspects may use (config ``aspect_tool_locks``).

``{"generate_gcode": ["brigid"], "group:web": ["nyx", "eris"], "feature:vision": ["brigid"]}``. A key is a tool name,
a glob, a ``group:*`` as in tools_deny, or a ``feature:<id>``. A tool under several locks needs an aspect that is on all
of them. Empty by default: every aspect may use every tool. Tools switched off for everyone (``tools_deny``) go through
the same gate: code that narrows or widens the offer cannot bring one back.
"""
from __future__ import annotations

import re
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
    """{tool: aspects it is reserved for} for every tool this aspect may not use; [] when it is off for everyone."""
    from services.tools.tool_policy import denied_tools

    locks = cfg.get("aspect_tool_locks")
    aid = (aspect_id or "").strip().lower()
    out: dict[str, list[str]] = {}
    for token, value in (locks if isinstance(locks, dict) else {}).items():
        owners = _owners(value)
        if owners and aid not in owners:
            out.update(dict.fromkeys(expand_lock(str(token).strip(), tools, cfg), owners))
    return {**out, **{t: [] for t in denied_tools(cfg, tools)}}


def lock_refusal(tool: str, state: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any] | None:
    """The step result when the answering aspect may not use ``tool``, else None."""
    from layla.tools.registry import TOOLS

    owners = locked_tools(str(state.get("aspect") or ""), TOOLS, cfg).get(tool)
    if owners is None:
        return None
    if not owners:
        return {"ok": False, "reason": "tool_off", "message": f"{tool} is switched off.",
                "hint": "Say so. It is switched back on in the Reserved tools screen."}
    who = " or ".join(owners)
    return {"ok": False, "reason": "aspect_locked", "message": f"{tool} is reserved for {who}.",
            "hint": f"Say so, and offer to switch to {who}."}


_NAMED_TOOL = re.compile(r"(?P<no>\b(?:don'?t|do not|never|not|without)\s+)?\b(?:use|using|run|call|with)\s+(?:the\s+)?`?"
                         r"(?P<tool>[a-z0-9]+(?:_[a-z0-9]+)+)\b", re.I)


def refused_tool_asked_for(message: str, state: dict[str, Any], cfg: dict[str, Any]) -> str | None:
    """A tool the operator names ("use list_dir") that this aspect may not use and has not been refused yet.

    It is not in the offer, so without this the model never learns why: live, it answered nothing at all."""
    done = {s.get("action") for s in state.get("steps") or [] if isinstance(s, dict)}
    for m in _NAMED_TOOL.finditer(message or ""):
        tool = m["tool"].lower()
        if not m["no"] and tool not in done and lock_refusal(tool, state, cfg):
            return tool
    return None
