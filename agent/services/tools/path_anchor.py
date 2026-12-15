"""Anchor a model's relative path arguments to the request's workspace, once, before anything acts on them.

Two owners used to resolve the same relative path differently: the file tools joined it to the configured
``sandbox_root``, while the approval preview (``approval_helpers``), postchecks and verification joined it to the
request's ``workspace_root``. Whenever the workspace is a sub-folder of the sandbox (the UI's normal case),
``read_file {"path": "notes.md"}`` looked in the wrong folder, and an approved ``write_file`` showed a diff of
``<workspace>/notes.md`` but wrote ``<sandbox>/notes.md``.

Rewriting the decision's args to absolute workspace paths here gives every later step one answer. Containment
is untouched: tools still refuse anything outside the sandbox, and nothing happens when the workspace is not
inside it.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("layla")

# Argument names that hold a filesystem location relative to the workspace.
_PATH_KEYS = ("path", "root", "repo", "cwd", "dest", "output_path")
# git tools take ``path`` relative to the repo they operate on, not to the workspace.
_REPO_RELATIVE_PATH_TOOLS_PREFIX = "git_"


def _anchor_one(value: Any, ws: Path) -> Any:
    if not isinstance(value, str):
        return value
    raw = value.strip()
    if raw.strip("/\\.") == "":
        return str(ws)
    p = Path(raw)
    if p.is_absolute() or raw.startswith("~"):
        return value
    alias = raw.replace("\\", "/").strip("/").removeprefix("./").strip("/").lower()
    if alias in ("workspace", ws.name.lower()) and not (ws / alias).exists():
        return str(ws)
    if p.root and not p.drive:  # Windows "/notes.md": rooted but drive-less -> workspace-relative
        raw = raw.lstrip("/\\")
    # "proj/notes.md" with the workspace itself named proj: the model repeated the folder's own name
    first, _, rest = alias.partition("/")
    if rest and first == ws.name.lower() and not (ws / first).exists():
        raw = raw.replace("\\", "/").strip("/").removeprefix("./").split("/", 1)[1]
    return str((ws / raw).resolve())


def _anchor_args(tool: str, args: dict, ws: Path) -> dict:
    out = dict(args)
    for key in _PATH_KEYS:
        if key not in out:
            continue
        if key == "path" and str(tool).startswith(_REPO_RELATIVE_PATH_TOOLS_PREFIX):
            continue
        out[key] = _anchor_one(out[key], ws)
    return out


def anchor_relative_paths(decision: dict | None, workspace: str | None) -> dict | None:
    """Return ``decision`` with relative path args (and those of its ``batch_tools``) joined to ``workspace``.

    No-op when the workspace is unset, missing, equal to the sandbox root, or outside the sandbox.
    """
    if not isinstance(decision, dict) or not (workspace or "").strip():
        return decision
    try:
        from layla.tools.sandbox_core import _get_sandbox

        ws = Path(workspace).expanduser().resolve()
        if not ws.is_dir():
            return decision
        sandbox = _get_sandbox()
        if ws == sandbox:
            return decision
        ws.relative_to(sandbox)  # ValueError when the workspace is outside the sandbox
    except (RuntimeError, ValueError, OSError):
        return decision
    out = dict(decision)
    if isinstance(out.get("args"), dict) and out.get("tool"):
        out["args"] = _anchor_args(str(out["tool"]), out["args"], ws)
    batch = out.get("batch_tools")
    if isinstance(batch, list):
        out["batch_tools"] = [
            {**bt, "args": _anchor_args(str(bt.get("tool") or ""), bt["args"], ws)}
            if isinstance(bt, dict) and isinstance(bt.get("args"), dict) else bt
            for bt in batch
        ]
    return out
