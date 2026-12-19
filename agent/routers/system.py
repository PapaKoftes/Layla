"""Health, version, updates, diagnostics, usage, and related system endpoints (extracted from main)."""
from __future__ import annotations

import asyncio
import logging
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from version import __version__

logger = logging.getLogger("layla")

router = APIRouter(tags=["system"])

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _health_checks() -> tuple[bool, str]:
    """Returns (ok, detail). Config and DB must pass; model/remote not checked (slow)."""
    try:
        import runtime_safety

        cfg = runtime_safety.load_config()
        if not isinstance(cfg, dict):
            return False, "config_invalid"
    except Exception as e:
        logger.debug("health config: %s", e)
        return False, "config_load_failed"
    try:
        from layla.memory.db import get_recent_learnings

        get_recent_learnings(n=1)
    except Exception as e:
        logger.debug("health db: %s", e)
        return False, "db_unavailable"
    # Lifecycle-1: a read-only / relocated DB previously reported healthy (the check was read-only).
    # Probe writability so a read-only mount or a full/locked-out DB surfaces here.
    try:
        import os as _os

        from layla.memory.db_connection import _resolve_db_path
        _dbp = _resolve_db_path()
        _target = _dbp if _dbp.exists() else _dbp.parent
        if not _os.access(str(_target), _os.W_OK):
            return False, "db_readonly"
    except Exception as e:
        logger.debug("health db writability: %s", e)
    return True, "ok"


@router.get("/debug/state")
def debug_execution_state(conversation_id: str = ""):
    """Last execution snapshot for a conversation (coordinator / agent loop)."""
    try:
        from shared_state import get_last_execution_snapshot

        cid = (conversation_id or "").strip() or "default"
        snap = get_last_execution_snapshot(cid)
        return {"ok": True, "conversation_id": cid, "snapshot": snap}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.get("/debug/tasks")
def debug_tasks(conversation_id: str = "", limit: int = 40):
    """Recent persisted coordinator tasks."""
    try:
        from layla.memory.db import list_persistent_tasks

        rows = list_persistent_tasks(
            limit=limit,
            conversation_id=(conversation_id or "").strip() or None,
        )
        return {"ok": True, "tasks": rows}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e), "tasks": []}, status_code=500)


@router.get("/usage")
def usage():
    """Per-session token usage (prompt, completion, request count)."""
    try:
        from services.llm.llm_gateway import get_token_usage

        return get_token_usage()
    except Exception as e:
        logger.debug("usage endpoint: %s", e)
        return {"error": str(e)}


@router.get("/history")
def session_prompt_history(limit: int = 50):
    """Recent user prompts stored from /agent (for UI recall)."""
    try:
        from layla.memory.db import get_recent_session_prompts

        return {"prompts": get_recent_session_prompts(limit=limit)}
    except Exception as e:
        return JSONResponse({"error": str(e), "prompts": []}, status_code=500)


@router.get("/skills")
def list_skills_api():
    """Markdown skills under workspace .layla/skills, skills/, .claude/skills."""
    try:
        import runtime_safety
        from services import skills as skills_mod

        cfg = runtime_safety.load_config()
        wr = (cfg.get("sandbox_root") or str(REPO_ROOT)).strip()
        loaded = skills_mod.load_skills(wr)
        return {
            "skills": [
                {"name": s.name, "triggers": s.triggers, "description": s.description, "path": s.path}
                for s in loaded
            ]
        }
    except Exception as e:
        return JSONResponse({"error": str(e), "skills": []}, status_code=500)


@router.get("/version")
def version():
    return {"ok": True, "version": __version__}


@router.get("/update/check")
def update_check():
    try:
        import runtime_safety
        from services.infrastructure.auto_updater import check_update
        from services.infrastructure.release_updater import is_installed_mode

        cfg = runtime_safety.load_config()
        out = check_update(__version__, str(cfg.get("github_repo") or ""))
        if isinstance(out, dict):
            out["update_channel"] = "release" if is_installed_mode() else "git"
        return out
    except Exception as e:
        return {"ok": False, "error": f"update_check_failed: {e}"}


@router.post("/update/apply")
def update_apply(request: Request, req: dict | None = None):
    # Self-update pulls code and restarts — as dangerous as /approve, and it is on the remote
    # allowlist ('/update/'), so a remote Bearer-authed caller could otherwise trigger a code
    # pull+restart. Gate to the direct-local operator only (audit wf_b0ad28f4 security finding).
    from routers.approvals import _require_local
    _local = _require_local(request)
    if _local is not None:
        return _local
    req = req or {}
    allow_run = req.get("allow_run") is True
    if not allow_run:
        return JSONResponse({"ok": False, "error": "allow_run_required"}, status_code=403)
    try:
        import runtime_safety
        from services.infrastructure.auto_updater import apply_update
        from services.infrastructure.release_updater import apply_release_update, is_installed_mode

        if not runtime_safety.is_tool_allowed("shell"):
            return JSONResponse({"ok": False, "error": "approval_required_for_shell"}, status_code=403)
        if is_installed_mode():
            return apply_release_update()
        return apply_update(REPO_ROOT)
    except Exception as e:
        return {"ok": False, "error": f"update_apply_failed: {e}"}


@router.post("/undo")
def undo():
    """Revert last Layla auto-commit (git revert HEAD --no-edit). Requires git_auto_commit."""
    try:
        from shared_state import get_last_layla_commit

        repo, _ = get_last_layla_commit()
        if not repo:
            return JSONResponse({"ok": False, "error": "No Layla commit to undo"})
        r = subprocess.run(
            ["git", "revert", "HEAD", "--no-edit"],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode != 0:
            return JSONResponse({"ok": False, "error": r.stderr or r.stdout or "git revert failed"})
        return {"ok": True, "message": "Reverted last Layla commit"}
    except Exception as e:
        logger.debug("undo failed: %s", e)
        return JSONResponse({"ok": False, "error": str(e)})


@router.get("/health")
def health(request: Request):
    ok, detail = _health_checks()
    try:
        from services.llm.llm_gateway import _llm, model_loaded_status

        model_loaded = _llm is not None
        model_status = model_loaded_status()
    except Exception:
        model_loaded = False
        model_status = {}
    try:
        from layla.tools.registry import TOOLS

        tools_registered = len(TOOLS)
    except Exception:
        tools_registered = 0
    try:
        from layla.memory.db import count_learnings, get_active_study_plans

        learnings = count_learnings()
        study_plans = len(get_active_study_plans())
    except Exception:
        learnings = 0
        study_plans = 0
    cfg: dict = {}
    try:
        import runtime_safety

        cfg = runtime_safety.load_config()
        vector_store = "enabled" if cfg.get("use_chroma") else "disabled"
    except Exception:
        vector_store = "unknown"
    db_ok = ok
    chroma_ok = False
    deep = ((request.query_params.get("deep") or "").strip().lower() == "true")
    uptime_seconds = time.time() - getattr(request.app.state, "start_time", time.time())
    payload = {
        "status": "ok" if ok else "degraded",
        "db_ok": db_ok,
        "chroma_ok": chroma_ok,
        "uptime_seconds": uptime_seconds,
        "model_loaded": model_loaded,
        "tools_registered": tools_registered,
        "learnings": learnings,
        "study_plans": study_plans,
        "vector_store": vector_store,
        "knowledge_index_ready": getattr(request.app.state, "knowledge_index_ready", None),
        "knowledge_index_status": getattr(request.app.state, "knowledge_index_status", None),
    }
    try:
        from services.infrastructure.degraded import get_degraded
        payload["degraded"] = get_degraded()
    except Exception:
        payload["degraded"] = {}
    try:
        import urllib.error
        import urllib.request

        ollama_url = (cfg.get("ollama_base_url") or "").strip().rstrip("/")
        ollama_st = "not_configured"
        if ollama_url:
            try:
                urllib.request.urlopen(f"{ollama_url}/api/tags", timeout=2)
                ollama_st = "ok"
            except (urllib.error.URLError, TimeoutError, OSError):
                ollama_st = "unreachable"
        payload["backends"] = {
            "llama_cpp": {"status": "ok" if model_loaded else "not_loaded"},
            "ollama": {"status": ollama_st, "url": ollama_url or None},
        }
    except Exception:
        pass
    if cfg.get("model_server_enabled"):
        # The managed engine IS the model: "loaded" means it answers, and a crash or bad path is shown, not
        # hidden behind a generic "model not loaded".
        try:
            from services.llm import model_server as _ms

            _mss = _ms.status(cfg)
            payload["model_server"] = _mss
            payload["model_loaded"] = model_loaded = _mss.get("status") == "ready"
            payload.setdefault("backends", {})["model_server"] = {"status": _mss.get("status"),
                                                                   "url": _mss.get("url")}
            if _mss.get("status") not in ("ready", "starting"):
                model_status = {"error": f"Model server {_mss.get('status')}: {_mss.get('error') or ''}".strip()}
        except Exception as _mse:
            logger.debug("model_server health skipped: %s", _mse)
    _kie = getattr(request.app.state, "knowledge_index_error", None)
    if _kie:
        payload["knowledge_index_error"] = _kie
    if model_status:
        payload["model_error"] = model_status.get("error")
    try:
        mw = ""
        if isinstance(model_status, dict):
            mw = (model_status.get("error") or "").strip()
        remote_ok = bool(isinstance(model_status, dict) and model_status.get("remote"))
        http_backend = bool((cfg.get("llama_server_url") or "").strip() or (cfg.get("ollama_base_url") or "").strip())
        pending_bg = (REPO_ROOT / "agent" / ".layla_pending_model.json").is_file()
        payload["pending_background_model"] = pending_bg
        model_on_disk = False
        try:
            import runtime_safety as _rs

            model_on_disk = _rs.resolve_model_path(cfg).exists()
        except Exception:
            model_on_disk = False
        try:
            if model_on_disk:
                (REPO_ROOT / "agent" / ".layla_model_ready.flag").unlink(missing_ok=True)
        except Exception:
            pass
        if not mw and not model_loaded and not remote_ok and not http_backend:
            mw = "Model not loaded into inference engine."
        # Only soften warnings while a background download is in flight and the GGUF is not on disk yet.
        if mw and pending_bg and not model_on_disk:
            mw = ""
        if mw:
            payload["model_health_warning"] = mw
    except Exception:
        pass
    try:
        from services.infrastructure.system_optimizer import get_summary

        payload["system_optimizer"] = get_summary()
    except Exception:
        pass
    try:
        from services.infrastructure.resource_manager import classify_load

        payload["resource_load"] = classify_load()
    except Exception:
        pass
    try:
        from services.llm.llm_gateway import get_token_usage

        payload["token_usage"] = get_token_usage()
    except Exception:
        pass
    try:
        from services.retrieval.completion_cache import get_cache_stats

        payload["cache_stats"] = get_cache_stats()
    except Exception:
        pass
    try:
        from services.retrieval.response_cache import get_response_cache_stats

        payload["response_cache_stats"] = get_response_cache_stats()
    except Exception:
        pass
    # Syncthing sync status (Phase 8 promotion)
    try:
        from services.infrastructure.syncthing_sync import get_status as _syncthing_status

        _sync = _syncthing_status()
        if _sync.get("enabled"):
            payload["syncthing"] = {
                "enabled": True,
                "running": _sync.get("running", False),
                "folder_state": _sync.get("folder_state", "unknown"),
                "completion": _sync.get("completion", 0.0),
                "devices": len(_sync.get("devices", [])),
                "error": _sync.get("error"),
            }
    except Exception:
        pass
    try:
        from services.infrastructure.system_optimizer import get_effective_config
        from services.observability.health_snapshot import (
            build_dependency_status,
            build_effective_config_public,
            build_features_enabled,
        )

        _eff = get_effective_config(cfg)
        payload["effective_limits"] = {
            "max_tool_calls": _eff.get("max_tool_calls"),
            "max_runtime_seconds": _eff.get("max_runtime_seconds"),
            "research_max_tool_calls": _eff.get("research_max_tool_calls"),
            "research_max_runtime_seconds": _eff.get("research_max_runtime_seconds"),
            "completion_max_tokens": _eff.get("completion_max_tokens"),
            "tool_loop_detection_enabled": bool(_eff.get("tool_loop_detection_enabled")),
            "performance_mode": cfg.get("performance_mode"),
            "completion_cache_enabled": bool(_eff.get("completion_cache_enabled")),
            "response_cache_enabled": bool(_eff.get("response_cache_enabled")),
            "anti_drift_prompt_enabled": bool(_eff.get("anti_drift_prompt_enabled", True)),
            "max_active_runs": cfg.get("max_active_runs"),
            "max_cpu_percent": cfg.get("max_cpu_percent"),
            "max_ram_percent": cfg.get("max_ram_percent"),
            "warn_cpu_percent": cfg.get("warn_cpu_percent"),
            "hard_cpu_percent": cfg.get("hard_cpu_percent"),
            "chat_light_max_runtime_seconds": _eff.get("chat_light_max_runtime_seconds")
            if _eff.get("chat_light_max_runtime_seconds") is not None
            else cfg.get("chat_light_max_runtime_seconds"),
            "ui_agent_stream_timeout_seconds": cfg.get("ui_agent_stream_timeout_seconds"),
            "ui_agent_json_timeout_seconds": cfg.get("ui_agent_json_timeout_seconds"),
            "ui_stalled_silence_ms": cfg.get("ui_stalled_silence_ms"),
        }
        # Hardware-adaptive optimization: which tier was detected + applied (or null if opted out).
        payload["auto_tune"] = {
            "enabled": bool(cfg.get("auto_tune_enabled", True)),
            "tier": cfg.get("_auto_tune_tier"),
        }
        try:
            mf = (cfg.get("model_filename") or "")
            payload["active_model"] = Path(str(mf)).name if mf else ""
            # Lifecycle-1: surface whether the configured model file actually exists on disk, so a
            # missing GGUF is visible in /health instead of only failing at the first inference.
            try:
                import runtime_safety as _rs_h
                _mdir = Path(cfg.get("models_dir") or _rs_h.default_models_dir())
                payload["model_present"] = bool(mf) and (_mdir / Path(str(mf)).name).exists()
            except Exception:
                payload["model_present"] = None
        except Exception:
            payload["active_model"] = ""
        payload["effective_config"] = build_effective_config_public(cfg, _eff)
        payload["features_enabled"] = build_features_enabled(cfg, _eff)
        payload["config"] = {
            "deliberation_mode": str(cfg.get("deliberation_mode", "auto")),
        }
        deps = build_dependency_status(probe_chroma=deep)
        payload["dependencies"] = deps
        if deep and deps.get("chroma") != "missing":
            payload["chroma_ok"] = deps.get("chroma") == "ok"
    except Exception:
        pass
    try:
        from services.llm.model_router import get_model_routing_summary

        payload["model_routing"] = get_model_routing_summary(cfg)
    except Exception:
        pass
    try:
        if not getattr(request.app.state, "subproc_gguf_operator_hint_shown", False):
            from services.llm.inference_router import inference_backend_uses_local_gguf

            if bool(cfg.get("background_use_subprocess_workers")) and inference_backend_uses_local_gguf(cfg):
                request.app.state.subproc_gguf_operator_hint_shown = True
                payload.setdefault("operator_hints", []).append(
                    "background_use_subprocess_workers with local llama_cpp loads a GGUF per worker process; "
                    "set llama_server_url or ollama_base_url for centralized HTTP inference."
                )
    except Exception:
        pass
    if not ok:
        payload["detail"] = detail
        return JSONResponse(payload, status_code=503)
    return payload


@router.get("/health/context_budget")
def health_context_budget():
    """
    Per-section context token usage vs allocated budgets.

    Returns sections dict (used/budget/pct per key), warnings, dropped/truncated lists.
    Call after any /agent run to see how context was allocated last turn.
    """
    try:
        from services.context.context_budget import build_budget_telemetry
        from services.context.context_manager import get_last_prompt_metrics

        metrics, n_ctx = get_last_prompt_metrics()
        return {"ok": True, **build_budget_telemetry(n_ctx=n_ctx, last_metrics=metrics)}
    except Exception as e:
        logger.debug("context_budget endpoint: %s", e)
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.get("/health/trace")
def health_trace(request: Request):
    """
    Last N per-request traces: tokens, latency phases, aspect, reasoning mode, status.

    Query params:
        n   -- number of traces to return (default 20, max 200)
        fmt -- "summary" returns one-line strings; omit for full dicts

    Example:
        GET /health/trace?n=5
        GET /health/trace?n=10&fmt=summary
    """
    try:
        from services.observability.request_tracer import get_recent_traces, get_trace_summary

        raw_n = (request.query_params.get("n") or "20").strip()
        try:
            n = max(1, min(200, int(raw_n)))
        except ValueError:
            n = 20
        fmt = (request.query_params.get("fmt") or "").strip().lower()

        traces = get_recent_traces(n=n)
        # Phase B Fix 2: expose the canonical pre/post-optimizer goal text so
        # callers can verify the user's words survived the optimizer rewrite.
        goal_view: dict = {}
        try:
            from agent_loop import get_last_goal_optimized, get_last_goal_original
            goal_view = {
                "goal_original": get_last_goal_original(),
                "goal_optimized": get_last_goal_optimized(),
            }
        except Exception:
            goal_view = {}
        if fmt == "summary":
            return {"ok": True, "count": len(traces), "traces": [get_trace_summary(t) for t in traces], **goal_view}
        return {"ok": True, "count": len(traces), "traces": traces, **goal_view}
    except Exception as e:
        logger.debug("health/trace endpoint: %s", e)
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.get("/health/deps")
def health_deps(request: Request):
    """Lightweight dependency matrix; optional Chroma vector probe via ?deep=true."""
    deep = ((request.query_params.get("deep") or "").strip().lower() == "true")
    try:
        from services.observability.health_snapshot import build_dependency_status

        return {"dependencies": build_dependency_status(probe_chroma=deep)}
    except Exception as e:
        return {"dependencies": {}, "error": str(e)}


@router.get("/models/providers")
def models_providers():
    """LiteLLM multi-provider gateway status and health."""
    try:
        from services.llm.litellm_gateway import get_gateway_info
        return get_gateway_info()
    except ImportError:
        return {"installed": False, "enabled": False, "error": "litellm not installed"}
    except Exception as e:
        return {"installed": False, "enabled": False, "error": str(e)}


@router.get("/models/providers/{provider}/status")
def provider_status(provider: str):
    """Health status for a specific LLM provider."""
    try:
        from services.infrastructure.provider_health import get_provider_status
        return get_provider_status(provider)
    except Exception as e:
        return {"name": provider, "error": str(e)}


@router.get("/models/costs")
def models_costs():
    """Cost tracking across all LLM providers."""
    try:
        from services.infrastructure.provider_health import get_cost_by_provider, get_total_cost
        return {
            "total_cost_usd": get_total_cost(),
            "by_provider": get_cost_by_provider(),
        }
    except Exception as e:
        return {"error": str(e)}


@router.get("/local_access_info")
def local_access_info():
    """Return LAN URL for phone/remote access. Safe to call from the UI."""
    import socket

    import runtime_safety

    cfg = runtime_safety.load_config()
    port = int(cfg.get("port", 8000))
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0)
        s.connect(("8.8.8.8", 80))
        lan_ip = s.getsockname()[0]
        s.close()
    except Exception:
        try:
            lan_ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            lan_ip = "127.0.0.1"
    url = f"http://{lan_ip}:{port}"
    remote_enabled = bool(cfg.get("remote_enabled", False))
    api_key_set = bool((cfg.get("remote_api_key") or "").strip())
    return {
        "ok": True,
        "url": url,
        "lan_ip": lan_ip,
        "port": port,
        "remote_enabled": remote_enabled,
        "api_key_required": api_key_set,
        "ui_url": url + "/ui",
    }


@router.get("/doctor")
def doctor():
    """Full system diagnostics. Same as `layla doctor`."""
    try:
        from services.infrastructure.system_doctor import run_diagnostics

        return run_diagnostics(include_llm=False)
    except Exception as e:
        return {"status": "error", "error": str(e), "checks": {}}


@router.get("/doctor/capabilities")
def doctor_capabilities(
    browser_launch: bool = False,
    voice_micro: bool = False,
):
    """
    Extended capability probe (optional subsystems). Cheap by default.
    Set browser_launch=true to verify Chromium can launch (Playwright).
    Set voice_micro=true to run tiny STT/TTS calls (may download models; slow).
    """
    try:
        from services.infrastructure.system_doctor import run_capability_probe, run_diagnostics

        base = run_diagnostics(include_llm=False)
        probe = run_capability_probe(
            browser_launch=bool(browser_launch),
            voice_micro=bool(voice_micro),
        )
        base["capability_probe"] = probe
        return base
    except Exception as e:
        return {"status": "error", "error": str(e), "checks": {}}


@router.get("/session/stats")
def session_stats():
    """Alias-style session metrics (token_usage includes tool_calls, elapsed, tok/s)."""
    try:
        from services.llm.llm_gateway import get_token_usage

        return get_token_usage()
    except Exception as e:
        return {"error": str(e)}


@router.post("/remote/tunnel/start")
def remote_tunnel_start():
    """Start cloudflared quick tunnel (HTTPS URL) to this machine's Layla port."""
    try:
        import runtime_safety
        from services.infrastructure.tunnel_manager import start_quick_tunnel

        cfg = runtime_safety.load_config()
        port = int(cfg.get("port", 8000))
        local = f"http://127.0.0.1:{port}"
        cf = (cfg.get("cloudflared_path") or "").strip() or None
        return start_quick_tunnel(local_url=local, cloudflared=cf)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.get("/remote/tunnel/status")
def remote_tunnel_status():
    from services.infrastructure.tunnel_manager import tunnel_status

    return tunnel_status()


@router.post("/remote/tunnel/stop")
def remote_tunnel_stop():
    from services.infrastructure.tunnel_manager import stop_tunnel

    return stop_tunnel()


@router.get("/remote/tunnel/health")
def remote_tunnel_health():
    """Health check for the active tunnel."""
    try:
        from services.infrastructure.tunnel_manager import tunnel_status
        status = tunnel_status()
        url = status.get("url")
        if not url:
            return {"ok": False, "healthy": False, "reason": "no tunnel URL"}
        try:
            import urllib.request
            req = urllib.request.Request(url, method="HEAD")
            resp = urllib.request.urlopen(req, timeout=10)
            return {"ok": True, "healthy": True, "url": url, "status_code": resp.status}
        except Exception as e:
            return {"ok": True, "healthy": False, "url": url, "reason": str(e)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.post("/remote/token/rotate")
def remote_token_rotate():
    """Generate a new auth token, persist its hash, and return the token (shown once).

    THIS IS THE REMEDY THE REMOTE-ACCESS REFUSAL SENDS PEOPLE TO, so it has to work.
    (runtime_safety._invariant_remote_needs_credential declines remote_enabled with no
    credential and names this endpoint as the way to get one.)

    It wrote to a HARDCODED ``AGENT_DIR / "runtime_config.json"`` while every reader goes
    through ``runtime_safety.CONFIG_FILE``, which honours ``LAYLA_DATA_DIR``. On any installed
    or multi-profile instance those are different files, so the hash landed somewhere nothing
    reads: the operator was shown a token, told to save it, and remote access still had no
    credential. Caught by driving it — the rotate reported ok:true while the instance's own
    config file gained no ``tunnel_token_hash``.

    ``save_config_keys`` is the shared writer: correct path, read-modify-write under the config
    lock (a concurrent /settings save can no longer lose the hash, or be lost by it), atomic +
    fsynced, and subject to the config invariants like every other write.
    """
    try:
        import datetime

        import runtime_safety
        from services.governance.tunnel_auth import rotate_token

        cfg = runtime_safety.load_config()
        new_token, new_hash = rotate_token(cfg)
        saved = runtime_safety.save_config_keys(
            {
                "tunnel_token_hash": new_hash,
                "tunnel_token_created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            },
            editable_only=False,  # neither key is individually operator-editable
            clamp=False,
        )
        # Read back rather than assume: a token the operator saves but that was never stored is
        # the same false confirmation as a toast over a 404.
        stored = bool(runtime_safety.load_config().get("tunnel_token_hash"))
        if not stored:
            return JSONResponse({
                "ok": False,
                "error": "the new token's hash could not be saved, so it will not authenticate "
                         "anything — remote access still has no credential.",
            }, status_code=500)
        return {
            "ok": True,
            "token": new_token,
            "saved": saved,
            "message": "Save this token — it will not be shown again.",
        }
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.get("/remote/audit")
def remote_audit(days: int = 7, limit: int = 100, result: str = None):
    """Query tunnel access audit log."""
    try:
        from services.governance.tunnel_audit import query_log
        entries = query_log(days=days, limit=limit, result_filter=result)
        return {"ok": True, "entries": entries, "count": len(entries)}
    except Exception as e:
        return {"ok": False, "error": str(e), "entries": []}


@router.get("/remote/audit/summary")
def remote_audit_summary(days: int = 7):
    """Summarized audit stats."""
    try:
        from services.governance.tunnel_audit import get_summary
        return {"ok": True, **get_summary(days=days)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.get("/remote/tailscale/status")
def tailscale_status():
    """Get Tailscale VPN status."""
    try:
        from services.infrastructure.tailscale_manager import get_status
        return get_status()
    except Exception as e:
        return {"running": False, "error": str(e)}


@router.post("/remote/tailscale/start")
def tailscale_start():
    """Start Tailscale VPN."""
    try:
        import runtime_safety
        from services.infrastructure.tailscale_manager import start_tailscale
        cfg = runtime_safety.load_config()
        return start_tailscale(cfg)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.post("/remote/tailscale/stop")
def tailscale_stop():
    """Stop Tailscale VPN."""
    try:
        from services.infrastructure.tailscale_manager import stop_tailscale
        return stop_tailscale()
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.post("/remote/tailscale/funnel/start")
def tailscale_funnel_start():
    """Start Tailscale Funnel (public HTTPS)."""
    try:
        import runtime_safety
        from services.infrastructure.tailscale_manager import funnel_start
        cfg = runtime_safety.load_config()
        port = int(cfg.get("port", 8000))
        return funnel_start(port=port)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.post("/remote/tailscale/funnel/stop")
def tailscale_funnel_stop():
    """Stop Tailscale Funnel."""
    try:
        import runtime_safety
        from services.infrastructure.tailscale_manager import funnel_stop
        cfg = runtime_safety.load_config()
        port = int(cfg.get("port", 8000))
        return funnel_stop(port=port)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.get("/search/status")
def search_status():
    """Get status of all search backends."""
    try:
        from services.retrieval.search_router import get_search_status
        return get_search_status()
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.get("/skill_packs")
def skill_packs_list():
    from services.skills.skill_packs import list_installed

    return {"packs": list_installed()}


@router.post("/skill_packs/install")
async def skill_packs_install(req: Request):
    # Cloning an arbitrary repo to disk is remote-allowlisted ('/skill_packs') — gate the write to
    # the direct-local operator (audit wf_b0ad28f4 security finding). Execution is separately gated.
    from routers.approvals import _require_local
    _local = _require_local(req)
    if _local is not None:
        return _local
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON"}, status_code=400)
    url = (body.get("url") or "").strip()
    name = (body.get("name") or "").strip() or None
    if not url:
        return JSONResponse({"ok": False, "error": "url required"}, status_code=400)
    from services.skills.skill_packs import install_from_git

    return install_from_git(url, name=name)


@router.post("/skill_packs/remove")
async def skill_packs_remove(req: Request):
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON"}, status_code=400)
    pid = (body.get("id") or "").strip()
    if not pid:
        return JSONResponse({"ok": False, "error": "id required"}, status_code=400)
    from services.skills.skill_packs import remove_pack

    return remove_pack(pid)


@router.get("/rl/preferences")
def rl_preferences():
    """Return current RL tool preference table (PR #1 integration)."""
    try:
        from layla.memory.db import get_rl_preferences

        prefs = get_rl_preferences()
        return {"ok": True, "preferences": prefs}
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@router.post("/memory/rebuild")
async def memory_rebuild():
    """Rebuild Chroma learnings collection from SQLite (async fire-and-forget)."""

    async def _do_rebuild():
        try:
            from layla.memory.vector_store import rebuild_collection

            rebuild_collection()
            logger.info("memory rebuild complete")
        except Exception as e:
            logger.warning("memory rebuild failed: %s", e)

    asyncio.create_task(_do_rebuild())
    return JSONResponse({"ok": True, "status": "rebuilding"})


@router.get("/aspects/reload")
def aspects_reload():
    """Hot-reload aspect JSON definitions."""
    try:
        import orchestrator as _orch

        aspects = _orch.reload_aspects()
        return JSONResponse({"ok": True, "loaded": len(aspects)})
    except Exception as e:
        logger.warning("aspects reload failed: %s", e)
        return JSONResponse({"ok": False, "error": str(e), "loaded": 0})


@router.post("/agent/cancel/{conversation_id}")
def cancel_agent_run(conversation_id: str):
    """Signal cooperative cancellation for an in-flight agent run."""
    try:
        from shared_state import set_cancel

        cid = (conversation_id or "").strip() or "default"
        return {"ok": bool(set_cancel(cid))}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.get("/agent/cot_stats")
def get_cot_stats():
    """Phase 4.1: Return dual-model CoT cost accumulator stats (per-phase token estimates)."""
    try:
        from services.llm.model_router import get_cot_stats, split_cot_models
        stats = get_cot_stats()
        split = split_cot_models()
        return {
            "ok": True,
            "split_config": split,
            "accumulated": stats,
            "total_calls": sum(s.get("calls", 0) for s in stats),
            "total_estimated_tokens": sum(s.get("estimated_tokens", 0) for s in stats),
        }
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@router.delete("/agent")
def cancel_latest_agent_run():
    """Cancel the most recently started conversation run (same as PR #1 DELETE /agent)."""
    try:
        from shared_state import get_most_recent_conv_id, set_cancel

        cid = get_most_recent_conv_id()
        if not cid:
            return {"ok": False, "error": "no active conversation"}
        return {"ok": bool(set_cancel(cid))}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)
