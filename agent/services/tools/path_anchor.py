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
_PATH_KEYS = ("path", "root", "repo", "cwd", "dest", "output_path", "output", "output_dir", "file_path", "file",
              "path_a", "path_b", "db_path", "backup_path", "dxf_path", "gcode_path", "export_path", "original_path",
              "session_path", "workspace_root")
# ...and lists of locations.
_PATH_LIST_KEYS = ("paths", "workspace_roots")
# Arguments that are NOT locations for a given tool: check_ci's ``repo`` may be an "owner/name" GitHub slug.
_NOT_A_PATH = {("check_ci", "repo")}
# git tools take ``path`` relative to the repo they operate on, not to the workspace.
_REPO_RELATIVE_PATH_TOOLS_PREFIX = "git_"


def _anchor_one(value: Any, ws: Path) -> Any:
    if not isinstance(value, str):
        return value
    raw = value.strip()
    if raw == ":memory:":  # sql_query's in-memory database, not a file name
        return raw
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


# Parameters that mean "the project / repository to act on": left out, they are the request's workspace. Live sweep
# (2026-12-15): update_project_memory without workspace_root wrote .layla/project_memory.json at the SANDBOX root,
# a different project's memory; the git tools need ``repo`` and failed outright without it.
# "cwd": live (Qwen4), run_python was refused with "missing required arg 'cwd'" and the model then made up the output.
_DEFAULT_TO_WORKSPACE = ("workspace_root", "repo", "cwd")


def _workspace_defaults(tool: str, out: dict, ws: Path) -> None:
    try:
        import inspect

        from layla.tools.registry import TOOLS

        fn = (TOOLS.get(tool) or {}).get("fn")
        params = inspect.signature(inspect.unwrap(fn)).parameters if fn else {}
    except Exception:
        return
    for key in _DEFAULT_TO_WORKSPACE:
        if key in params and not str(out.get(key) or "").strip():
            out[key] = str(ws)


def _anchor_args(tool: str, args: dict, ws: Path) -> dict:
    try:
        from layla.tools.registry import TOOLS
        from services.tools.tool_args import repair_arg_names

        out = dict(repair_arg_names((TOOLS.get(tool) or {}).get("fn"), dict(args)))
    except Exception:
        out = dict(args)
    _workspace_defaults(str(tool), out, ws)
    for key in _PATH_KEYS:
        if key not in out:
            continue
        if key in ("path", "file_path") and str(tool).startswith(_REPO_RELATIVE_PATH_TOOLS_PREFIX):
            continue
        if (str(tool), key) in _NOT_A_PATH:
            continue
        out[key] = _anchor_one(out[key], ws)
    # A table FILE given as the data ("data.csv" or ["data.csv"]) - cluster_data reads it (live: it was taken as
    # the data itself). Only a name with a table suffix that exists in the workspace; real data is untouched.
    _d = out.get("data")
    _dn = _d[0] if isinstance(_d, list) and len(_d) == 1 else _d
    if isinstance(_dn, str) and _dn.lower().endswith((".csv", ".tsv", ".json", ".xlsx", ".xls")) \
            and not Path(_dn).is_absolute() and (ws / _dn).is_file():
        out["data"] = str((ws / _dn).resolve())
    # git_clone from a LOCAL repository named relative to the workspace ("remote.git"): git resolved it against
    # Layla's own folder ("repository 'remote.git' does not exist"). Real URLs and scp-style remotes are untouched.
    if str(tool) == "git_clone" and isinstance(out.get("url"), str):
        u = out["url"].strip()
        if u and "://" not in u and not u.startswith("git@") and not Path(u).is_absolute() and (ws / u).exists():
            out["url"] = str((ws / u).resolve())
    for key in _PATH_LIST_KEYS:
        if isinstance(out.get(key), list):
            out[key] = [_anchor_one(v, ws) for v in out[key]]
    return out


def anchor_relative_paths(decision: dict | None, workspace: str | None) -> dict | None:
    """Return ``decision`` with relative path args (and those of its ``batch_tools``) joined to ``workspace``.

    No-op when the workspace is unset, missing, or outside the sandbox. A workspace that IS the sandbox root is
    anchored too: the file tools join to the sandbox themselves, but detect_scenes, project_discovery and the rest
    take ``Path(path)`` as given, so live (2026-12-15) "clip.avi" and "proj" were looked up in Layla's own folder.
    """
    if not isinstance(decision, dict) or not (workspace or "").strip():
        return decision
    try:
        from layla.tools.sandbox_core import _get_sandbox

        ws = Path(workspace).expanduser().resolve()
        if not ws.is_dir():
            return decision
        ws.relative_to(_get_sandbox())  # ValueError when the workspace is outside the sandbox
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
