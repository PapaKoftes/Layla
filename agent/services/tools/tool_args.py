"""
Validate tool `args` from structured LLM decisions before dispatch.
Returns None if OK; otherwise an error dict for the agent loop (ok: False).
Gated by runtime_config tool_args_validation_enabled (default True).
"""
from __future__ import annotations

from typing import Any

# Per-tool: required keys and expected types (value must be instance or None for optional).
# Every tool marked "dangerous: True" in domain manifests MUST have an entry here.
TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    # ── shell / system ───────────────────────────────────────────────────
    # The shell handler (tool_dispatch._handle_shell) takes argv as a list or a command string, or
    # "command"/"cmd". Live, the forced shell call was rejected here for a shape the handler accepts,
    # so "Run the shell command: git --version" never reached the approval gate.
    "shell": {
        "required": [],
        "any_of": ["argv", "command", "cmd"],
        "types": {"argv": (list, str), "command": str, "cmd": str, "cwd": str},
    },
    "shell_session_start": {
        "required": [],
        "types": {"argv": list, "cwd": str},
    },
    "pip_install": {
        "required": ["packages"],
        "types": {"packages": (str, list), "cwd": str},
    },
    "docker_run": {
        "required": ["image"],
        "types": {"image": str, "args": str, "name": str, "rm": bool},
    },
    # ── learned skills (approval-gated: replays a recorded tool sequence) ─
    "invoke_skill": {
        "required": ["name"],
        "types": {"name": str, "params": dict},
    },
    # ── system capture (now approval-gated: privacy-sensitive) ───────────
    "clipboard_read": {
        "required": [],
        "types": {},
    },
    "screenshot_desktop": {
        "required": [],
        "types": {"region": list, "output_path": str},
    },
    # ── filesystem write ─────────────────────────────────────────────────
    "write_file": {
        "required": ["path", "content"],
        "types": {"path": str, "content": str},
    },
    "write_files_batch": {
        "required": ["files"],
        "types": {"files": list},
    },
    "search_replace": {
        "required": ["root", "find", "replace"],
        "types": {"root": str, "find": str, "replace": str,
                  "file_glob": str, "dry_run": bool},
    },
    "replace_in_file": {
        "required": ["path", "old_text", "new_text"],
        "types": {"path": str, "old_text": str, "new_text": str, "count": int},
    },
    "apply_patch": {
        "required": ["original_path", "patch_text"],
        "types": {"original_path": str, "patch_text": str},
    },
    "write_csv": {
        "required": ["path", "rows"],
        "types": {"path": str, "rows": list, "headers": list},
    },
    "merge_pdf": {
        "required": ["paths", "output"],
        "types": {"paths": list, "output": str},
    },
    "extract_archive": {
        "required": ["path"],
        "types": {"path": str, "dest": str},
    },
    "create_archive": {
        "required": ["paths", "output"],
        "types": {"paths": list, "output": str, "format": str},
    },
    "restore_file_checkpoint": {
        "required": ["checkpoint_id"],
        "types": {"checkpoint_id": str},
    },
    "scan_repo": {
        "required": [],
        "types": {"workspace_root": str, "dry_run": bool, "max_files": int},
    },
    "update_project_memory": {
        "required": [],
        "types": {"workspace_root": str, "patch": dict},
    },
    # ── code execution ───────────────────────────────────────────────────
    "run_python": {
        "required": ["code", "cwd"],
        "types": {"code": str, "cwd": str},
    },
    "run_tests": {
        "required": [],
        "types": {"cwd": str, "pattern": str, "extra_args": str, "timeout_s": int},
    },
    "rename_symbol": {
        "required": ["root", "old_name", "new_name"],
        "types": {"root": str, "old_name": str, "new_name": str,
                  "symbol_type": str, "file_glob": str, "apply": bool},
    },
    "code_format": {
        "required": ["path"],
        "types": {"path": str, "formatter": str},
    },
    "generate_gcode": {
        "required": ["dxf_path", "output_path"],
        "types": {"dxf_path": str, "output_path": str, "layer": str,
                  "depth_mm": (int, float), "feed_rate": int, "safe_z": (int, float)},
    },
    # ── git ──────────────────────────────────────────────────────────────
    "git_commit": {
        "required": ["message"],
        "types": {"message": str, "repo": str, "add_all": bool},
    },
    "git_push": {
        "required": ["repo"],
        "types": {"repo": str, "remote": str, "branch": str},
    },
    "git_pull": {
        "required": [],  # dispatch fills in repo after this check
        "types": {"repo": str, "remote": str, "branch": str},
    },
    "git_revert": {
        "required": ["repo", "commit"],
        "types": {"repo": str, "commit": str, "no_commit": bool},
    },
    "git_clone": {
        "required": ["url", "dest"],
        "types": {"url": str, "dest": str, "depth": int},
    },
    "git_worktree_add": {
        "required": ["repo", "path"],
        "types": {"repo": str, "path": str, "branch": str, "new_branch": str},
    },
    "git_worktree_remove": {
        "required": ["repo", "path"],
        "types": {"repo": str, "path": str, "force": bool},
    },
    # ── search / retrieval ───────────────────────────────────────────────
    "search_codebase": {
        "required": ["symbol"],
        "types": {"symbol": str, "root": str},
    },
    "vector_search": {
        "required": ["query"],
        "types": {"query": str, "collection": str, "k": int},
    },
    # ── automation / IO ──────────────────────────────────────────────────
    "send_email": {
        "required": ["to", "subject", "body"],
        "types": {"to": str, "subject": str, "body": str,
                  "smtp_host": str, "smtp_port": int, "username": str, "password": str},
    },
    # Outbound webhooks: both carry a model-chosen destination URL, so the schema is the first
    # thing that rejects a malformed/hallucinated call before the SSRF guard and approval gate.
    "http_request": {
        "required": ["url"],
        "types": {"url": str, "method": str, "body": str, "headers": dict, "timeout": (int, float)},
    },
    "send_webhook": {
        "required": ["url", "payload"],
        "types": {"url": str, "payload": dict, "method": str},
    },
    "discord_send": {
        "required": [],  # content OR embed; the impl rejects the empty case with a clear error
        "types": {"content": str, "embed": dict, "webhook_url": str},
    },
    "github_pr": {
        "required": ["repo_slug", "title", "head"],
        "types": {"repo_slug": str, "title": str, "head": str,
                  "base": str, "body": str, "token": str},
    },
    "calendar_add_event": {
        "required": ["path", "summary", "start"],
        "types": {"path": str, "summary": str, "start": str,
                  "end": str, "description": str},
    },
    "click_ui": {
        "required": ["x", "y"],
        "types": {"x": int, "y": int, "button": str, "clicks": int},
    },
    "type_text": {
        "required": ["text"],
        "types": {"text": str, "interval": (int, float)},
    },
    "fabrication_assist_run": {
        "required": ["objective"],
        "types": {"objective": str, "session_path": str,
                  "runner_request": str, "workspace_root": str},
    },
    # ── content creation ─────────────────────────────────────────────────
    "create_svg": {
        "required": ["path", "content"],
        "types": {"path": str, "content": str},
    },
    "create_mermaid": {
        "required": ["path", "content"],
        "types": {"path": str, "content": str},
    },
    "mcp_tools_call": {
        "required": [],
        "types": {"mcp_server": str, "tool_name": str, "arguments": dict},
    },
    "run_skill_pack": {
        "required": ["pack"],
        # payload/args are deliberately tolerant of both shapes here because the impl is too
        # (a JSON string or an object; an argv list or a bare string) — the two layers must agree.
        "types": {"pack": str, "payload": (str, dict), "args": (str, list), "timeout_seconds": int},
    },
    "notebook_edit_cell": {
        "required": ["path"],
        "types": {"path": str, "cell_index": int, "source": str},
    },
    # ── geometry / fabrication ───────────────────────────────────────────
    "geometry_execute_program": {
        "required": ["program", "workspace_root"],
        "types": {"program": (str, dict), "workspace_root": str,
                  "output_basename": str},
    },
    "gencad_generate_toolpath": {
        "required": [],
        "types": {"file": str, "strategy": str, "workspace_root": str},
    },
    # ── memory ───────────────────────────────────────────────────────────
    "ingest_chat_export_to_knowledge": {
        "required": ["export_path"],
        "types": {"export_path": str, "label": str},
    },
}


def validate_tool_args(tool_name: str, args: dict[str, Any] | None) -> dict[str, Any] | None:
    """
    If validation fails, return {"ok": False, "error": "tool_args_validation_failed", "message": "..."}.
    """
    try:
        import runtime_safety

        if not runtime_safety.load_config().get("tool_args_validation_enabled", True):
            return None
    except Exception:
        return None
    schema = TOOL_SCHEMAS.get(tool_name)
    if not schema:
        return None
    if not isinstance(args, dict):
        return {
            "ok": False,
            "error": "tool_args_validation_failed",
            "message": f"{tool_name}: args must be an object",
        }
    req = schema.get("required") or []
    for key in req:
        val = args.get(key)
        if val is None:
            return {
                "ok": False,
                "error": "tool_args_validation_failed",
                "message": f"{tool_name}: missing required arg '{key}' (needs {', '.join(req)})",
            }
        if isinstance(val, str) and not val.strip():
            return {
                "ok": False,
                "error": "tool_args_validation_failed",
                "message": f"{tool_name}: empty required arg '{key}'",
            }
        if key == "argv" and isinstance(val, list):
            if not val:
                return {
                    "ok": False,
                    "error": "tool_args_validation_failed",
                    "message": f"{tool_name}: argv must be non-empty list",
                }
            if not all(isinstance(x, str) for x in val):
                return {
                    "ok": False,
                    "error": "tool_args_validation_failed",
                    "message": f"{tool_name}: argv must be a list of strings",
                }
    any_of = schema.get("any_of") or []
    if any_of:
        present = [k for k in any_of if args.get(k) not in (None, "", [])
                   and not (isinstance(args.get(k), str) and not args[k].strip())]
        if not present:
            return {
                "ok": False,
                "error": "tool_args_validation_failed",
                "message": f"{tool_name}: needs one of {', '.join(repr(k) for k in any_of)}",
            }
        argv = args.get("argv")
        if isinstance(argv, list) and not all(isinstance(x, str) for x in argv):
            return {
                "ok": False,
                "error": "tool_args_validation_failed",
                "message": f"{tool_name}: argv must be a list of strings",
            }
    types_map = schema.get("types") or {}
    for key, expected in types_map.items():
        if key not in args:
            continue
        val = args[key]
        if val is None:
            continue
        coerced = _json_for_container(val, expected)
        if coerced is not None:
            args[key] = val = coerced
        if isinstance(expected, tuple):
            if not isinstance(val, expected):
                return {
                    "ok": False,
                    "error": "tool_args_validation_failed",
                    "message": f"{tool_name}: arg '{key}' has wrong type",
                }
        elif not isinstance(val, expected):
            return {
                "ok": False,
                "error": "tool_args_validation_failed",
                "message": f"{tool_name}: arg '{key}' must be {expected.__name__}",
            }
    return None


def validate_tool_invocation(
    intent: str,
    decision: dict[str, Any] | None,
    goal: str,
    workspace: str,
) -> dict[str, Any] | None:
    """Only validate when model supplied non-empty args (structured tool calling)."""
    if not decision or intent in ("reason", "finish", "wakeup"):
        return None
    args = decision.get("args")
    if not isinstance(args, dict) or not args:
        return None
    return validate_tool_args(intent, args)


_PATH_PARAMS = frozenset({"path", "file_path", "dxf_path", "db_path", "export_path", "original_path",
                          "cwd", "root", "repo", "workspace_root"})
_PATH_ALIASES = frozenset({
    "path", "file", "filename", "file_name", "filepath", "file_path", "fname", "input", "input_path", "input_file",
    "src", "source", "source_path", "image", "image_path", "img", "img_path", "photo", "video", "video_path",
    "audio", "audio_path", "document", "doc", "doc_path", "pdf", "pdf_path", "target", "target_path", "location",
    "dir", "directory", "folder", "folder_path", "project", "project_path", "working_dir", "workdir", "repo_path",
})


# The search-term argument under the names models use for it. Live (Qwen4): search_codebase was called with
# {"query": ...} and refused with "missing required arg 'symbol'", so grep_code's request was never searched.
_TEXT_PARAMS = frozenset({"symbol", "query", "pattern", "text", "term", "keyword"})
_TEXT_ALIASES = frozenset({
    "symbol", "query", "q", "pattern", "search", "search_term", "search_query", "term", "keyword", "text", "regex",
    "needle", "identifier", "name", "function", "function_name", "class_name", "symbol_name",
})


def repair_arg_names(fn, args: dict) -> dict:
    """Rename a model's alias to the one required argument it left out ("image_path" for ``path``, "query" for
    ``symbol``). Only when exactly one required argument of that kind is missing and exactly one alias of it was
    given, so nothing the model said is ever guessed over. Returns a new dict (or ``args`` unchanged)."""
    import inspect

    if not isinstance(args, dict) or fn is None:
        return args
    try:
        params = inspect.signature(inspect.unwrap(fn)).parameters
    except (TypeError, ValueError):
        return args
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return args
    missing = [n for n, p in params.items()
               if p.default is inspect.Parameter.empty
               and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
               and args.get(n) in (None, "")]
    if len(missing) != 1:
        return args
    want = missing[0]
    group = _PATH_ALIASES if want in _PATH_PARAMS else (_TEXT_ALIASES if want in _TEXT_PARAMS else None)
    if group is None:
        return args
    given = [k for k in args if k not in params and k.lower() in group and isinstance(args.get(k), str)
             and args[k].strip()]
    if len(given) != 1:
        return args
    out = {k: v for k, v in args.items() if k != given[0] and k != want}
    out[want] = args[given[0]]
    return out


def invoke_tool(intent: str, fn, args: dict) -> dict:
    """Call a registry tool with MODEL-SUPPLIED args. Never raises on a bad argument name.

    THIS IS WHY THE AGENT HAD NEVER COMPLETED A TOOL-USING RUN. The call site was
    `TOOLS[intent]["fn"](**args)` — the model's arguments splatted straight into the function with no
    validation. A 3B invents plausible-but-wrong parameter names constantly, and every one of them
    raised TypeError:

        search_memories() got an unexpected keyword argument 'max_results'   (the real param is `n`)

    Because `record_step(state, ...)` runs AFTER the call, the exception meant the step was never
    recorded at all. Measured on the live DB: 104 completed runs over 16 days, ZERO with any tool
    step — not because tools were never chosen, but because choosing one with a single wrong argument
    name destroyed the turn before it could be logged. The caught exception then surfaced upstream as
    a plain reply, so the failure looked like "the model prefers to reason" instead of a crash.

    Model output is untrusted input. It is bound to the real signature here:
      * unknown kwargs are DROPPED (a near-miss like `max_results` should not lose the whole turn);
      * genuinely missing REQUIRED args return a structured error naming the accepted parameters, so
        the model can retry correctly rather than being told only that something failed;
      * a tool taking **kwargs is passed through untouched.

    Introspection is only possible because BL-381 restored `functools.wraps` on the registry
    decorator — before that every signature was erased and this fix could not have been written.
    """
    bound = bind_tool_args(intent, fn, args)
    if bound.get("error"):
        return {"ok": False, **bound["error"]}
    if bound.get("passthrough"):
        return _finite(fn(**args) if args else fn())
    known, dropped, accepted = bound["args"], bound["ignored"], bound["accepted"]
    try:
        out = fn(**known) if known else fn()
    except TypeError as e:
        # Signature-shaped failure that binding did not catch — report, do not crash the run.
        return {"ok": False, "error": f"{intent} rejected its arguments: {e}", "accepted_args": accepted}
    if dropped and isinstance(out, dict):
        out.setdefault("ignored_args", dropped)
    return _finite(out)


def _finite(value):
    """NaN / infinity (an empty spreadsheet cell, a zero-variance statistic) as None. JSON has no NaN: live, a
    read_excel result containing one made the whole POST /agent response fail with HTTP 500 and an empty reply."""
    import math

    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_finite(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_finite(v) for v in value)
    return value


def _json_for_container(val, expected):
    """A dict/list argument the model sent as JSON TEXT, parsed - or None. Live (Qwen4): update_project_memory's
    ``patch`` arrived as '{"todos": [...]}' and was rejected "must be dict"; the content was right."""
    import json as _json

    want = expected if isinstance(expected, tuple) else (expected,)
    if not isinstance(val, str) or not any(t in (dict, list) for t in want):
        return None
    s = val.strip()
    if not s or s[0] not in "{[":
        return None
    try:
        parsed = _json.loads(s)
    except ValueError:
        return None
    return parsed if isinstance(parsed, want) else None


def _container_from_annotation(ann) -> tuple:
    """(dict,) / (list,) when a parameter annotation is a dict or list type (also as a string), else ()."""
    text = ann if isinstance(ann, str) else getattr(ann, "__name__", None) or str(ann)
    head = str(text).replace("typing.", "").strip().lower()
    out = []
    if head.startswith("dict") or "| dict" in head or head.startswith("optional[dict"):
        out.append(dict)
    if head.startswith("list") or "| list" in head or head.startswith("optional[list"):
        out.append(list)
    return tuple(out)


def bind_tool_args(intent: str, fn, args: dict | None) -> dict:
    """Bind model-supplied ``args`` to ``fn``'s real signature (the one owner of that rule).

    Returns {"args": bound, "ignored": [...], "accepted": [...]}, or {"error": {...}} naming the accepted parameters
    when a required one is missing, or {"passthrough": True} for a **kwargs / uninspectable callable. Used when a
    call runs (invoke_tool) AND when it is queued for approval, so the operator approves a call that can run.
    """
    import inspect

    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return {"passthrough": True}
    params = sig.parameters
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return {"passthrough": True}
    args = repair_arg_names(fn, dict(args or {}))
    accepted = [n for n, p in params.items()
                if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)]
    known = {k: v for k, v in args.items() if k in params}
    dropped = sorted(set(args) - set(known))
    missing = [n for n, p in params.items()
               if p.default is inspect.Parameter.empty
               and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
               and n not in known]
    # Alias repair ("image_path" for `path`, "query" for `symbol`) happened above in repair_arg_names - one owner,
    # also run when the decision is anchored, so the schema check before dispatch sees the repaired names.
    if missing:
        return {"error": {"error": f"missing required argument(s) for {intent}: {', '.join(missing)}",
                          "accepted_args": accepted, "ignored_args": dropped}}
    for name, val in list(known.items()):
        kinds = _container_from_annotation(params[name].annotation)
        coerced = _json_for_container(val, kinds) if kinds else None
        if coerced is not None:
            known[name] = coerced
    return {"args": known, "ignored": dropped, "accepted": accepted}
