import asyncio
import json
import logging
import os
import queue
import shutil
import sys

# Python runtime gate: 3.11–3.12 supported; 3.13+ only if stack self-check passes (see setup/python_compat.py).
try:
    from setup.python_compat import (
        BLOCKER_CHROMADB_INCOMPATIBLE,
    )
    from setup.python_compat import (
        check_python_compatibility as _check_python_compatibility,
    )
except Exception as _compat_import_exc:
    sys.stderr.write(f"Layla: failed to load setup.python_compat: {_compat_import_exc}\n")
    raise SystemExit(1) from _compat_import_exc

_compat_result = _check_python_compatibility()
_compat_status = _compat_result.get("status")
_compat_blockers = list(_compat_result.get("critical_blockers") or [])

if _compat_status == "unsupported":
    sys.stderr.write(
        "Layla cannot start on this Python/runtime:\n"
        + "\n".join(f"  - {x}" for x in (_compat_result.get("issues") or ["unknown issue"]))
        + f"\nInterpreter: {_compat_result.get('version')}\n"
        "Install dependencies (see agent/requirements.txt) or use Python 3.11 or 3.12.\n"
    )
    raise SystemExit(1)

if _compat_status == "supported_unofficial":
    if BLOCKER_CHROMADB_INCOMPATIBLE in _compat_blockers:
        os.environ["LAYLA_CHROMA_DISABLED"] = "1"
        sys.stderr.write(
            "Layla: Semantic memory disabled (Chroma unavailable).\n"
            "Vector learnings / Chroma-backed retrieval are off until the stack matches this interpreter.\n"
        )
        sys.stderr.write(
            f"Layla: Python {_compat_result.get('version')} — CONDITIONALLY supported "
            f"(critical_blockers={_compat_blockers}, safe_mode={_compat_result.get('safe_mode')}). "
            "Prefer Python 3.11 or 3.12 for production.\n"
        )
    else:
        sys.stderr.write(
            f"Layla: Python {_compat_result.get('version')} — best-effort mode (dependency stack OK). "
            "Prefer Python 3.11 or 3.12 for production.\n"
        )

import threading
import time
import uuid
from collections import deque

# P1-6: event signalling clean shutdown to background threads
_shutdown_event = threading.Event()
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from agent_loop import _is_junk_reply, _quick_reply_for_trivial_turn, autonomous_run, stream_reason
from layla.time_utils import utcnow
from version import __version__

logger = logging.getLogger("layla")

# Anonymous access: we do not log client IP, auth headers, or other PII. No auth required for local use.
# Activity tracking and scheduler jobs are now in layla.scheduler.*
from layla.scheduler.activity import record_activity as touch_activity  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    _start_time = time.time()
    app.state.start_time = _start_time
    app.state.background_threads = []
    app.state.knowledge_index_ready = None
    app.state.knowledge_index_status = "unknown"
    app.state.knowledge_index_error = None
    try:
        from services.observability import log_agent_started
        log_agent_started()
    except Exception:
        pass
    # Install crash handler
    try:
        from services.infrastructure.crash_handler import install_crash_handler
        install_crash_handler()
    except Exception as _ch_err:
        logger.debug("crash handler install failed: %s", _ch_err)
    import logging as _logging
    log_level = os.getenv("LOG_LEVEL", "INFO").upper()
    log_level = getattr(_logging, log_level, _logging.INFO)
    # Custom formatter that gracefully handles missing task_ctx field.
    # The TaskContextFilter injects it, but records emitted before the filter
    # installs (or from loggers that bypass it) must not crash.
    class _SafeFormatter(_logging.Formatter):
        def format(self, record: _logging.LogRecord) -> str:
            if not hasattr(record, "task_ctx"):
                record.task_ctx = ""  # type: ignore[attr-defined]
            return super().format(record)

    if os.getenv("LAYLA_LOG_JSON") == "1":
        class JsonFormatter(_logging.Formatter):
            def format(self, record):
                return json.dumps({
                    "time": self.formatTime(record),
                    "level": record.levelname,
                    "name": record.name,
                    "message": record.getMessage(),
                })
        h = _logging.StreamHandler()
        h.setFormatter(JsonFormatter())
        _logging.getLogger().handlers = [h]
        _logging.getLogger().setLevel(log_level)
    else:
        fmt = _SafeFormatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s: %(task_ctx)s%(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        h = _logging.StreamHandler()
        h.setFormatter(fmt)
        _logging.getLogger().handlers = [h]
        _logging.getLogger().setLevel(log_level)

    # A local-first desktop app needs an on-disk log — the console handler above vanishes with the
    # window, so without this every user bug report is unactionable. Best-effort RotatingFileHandler in
    # the data dir (never break startup if the dir isn't writable). 5 MB x 3 keeps it bounded.
    try:
        from logging.handlers import RotatingFileHandler as _RFH
        from pathlib import Path as _P
        _log_dir = _P(os.getenv("LAYLA_DATA_DIR") or (_P.home() / ".layla")) / "logs"
        _log_dir.mkdir(parents=True, exist_ok=True)
        _fh = _RFH(str(_log_dir / "layla.log"), maxBytes=5_000_000, backupCount=3, encoding="utf-8")
        _fh.setFormatter(_SafeFormatter(fmt="%(asctime)s [%(levelname)s] %(name)s: %(task_ctx)s%(message)s",
                                        datefmt="%Y-%m-%d %H:%M:%S"))
        _logging.getLogger().addHandler(_fh)
    except Exception as _fh_err:
        logger.debug("file log handler setup skipped: %s", _fh_err)

    # Phase 4.3: install task-context filter so concurrent runs don't mix logs.
    # Must be on the root logger too — _SafeFormatter only supplies a fallback;
    # the filter populates the real workspace / aspect / task-id values.
    try:
        from services.infrastructure.task_context import install_filter as _install_task_ctx_filter
        _install_task_ctx_filter()          # root logger — so every handler gets task_ctx
        _install_task_ctx_filter("layla")   # layla logger for good measure
    except Exception:
        pass
    # ── Load runtime config (shared by all subsystems below) ────────────────
    import runtime_safety
    cfg = runtime_safety.load_config()
    # Honesty: warn if a storage-backend selection (vector_backend/search_backend) isn't dispatched.
    try:
        runtime_safety.validate_backend_selection(cfg)
    except Exception as _bse:
        logger.debug("backend-selection validation skipped: %s", _bse)

    # R6: minimal startup for TestClient-based tests. The heavy subsystems below
    # (embedder preload, scheduler, knowledge indexing, cluster/mDNS) block or
    # hang a TestClient lifespan when there's no model/scheduler/DB — which is why
    # these tests were CI-skipped. With this guard the routes still mount but the
    # blocking startup is skipped, so the TestClient suite runs on CI too. Set by
    # agent/tests/conftest.py; never set in production.
    if os.environ.get("LAYLA_MINIMAL_STARTUP") == "1":
        logger.info("LAYLA_MINIMAL_STARTUP=1 — skipping heavy startup subsystems (test mode)")
        yield
        return

    # ── Subsystem: Hardware detection ─────────────────────────────────────────
    if cfg.get("hardware_aware_startup", True):
        try:
            from services.infrastructure.hardware_detect import detect_hardware
            from services.infrastructure.setup_engine import detect_gpu, recommend_model
            h = detect_hardware()
            _vendor, _vram = detect_gpu()
            rec = recommend_model(float(h.get("ram_gb") or 0), _vram, _vendor)
            logger.info(
                "Hardware: %s RAM %.0fGB VRAM %.0fGB tier=%s | Recommended: %s (%s)",
                h.get("acceleration_backend", "none"),
                h.get("ram_gb", 0),
                h.get("vram_gb", 0),
                h.get("machine_tier", ""),
                rec.get("model_tier", ""),
                rec.get("suggestion", ""),
            )
        except Exception as e:
            logger.debug("hardware startup log skipped: %s", e)

    # ── Subsystem: Chroma knowledge indexing ──────────────────────────────────
    if cfg.get("use_chroma"):
        try:
            from layla.memory.vector_store import index_knowledge_docs
            from runtime_safety import knowledge_dir as _knowledge_root
            knowledge_dir = _knowledge_root()
            if knowledge_dir.exists():
                def _bg_index_knowledge() -> None:
                    try:
                        index_knowledge_docs(knowledge_dir)
                        logger.info("knowledge docs indexed for Chroma")
                    except Exception as _e:
                        logger.warning("knowledge index failed: %s", _e)

                _tracked_thread(_bg_index_knowledge, "knowledge-index-startup")
                logger.info("knowledge indexing thread started")
        except Exception as e:
            logger.warning("knowledge index failed: %s", e)

    # ── Subsystem: DB integrity gate (audit 3a) ───────────────────────────────
    # Verify the DB isn't corrupt BEFORE migrate() tries to touch it — a corrupt file otherwise
    # makes migrate() throw (swallowed below) and the app runs broken. Recovers from backup.
    try:
        from layla.memory.db_connection import verify_and_recover_db
        _db_state = verify_and_recover_db()
        if _db_state not in ("ok", "recovered"):
            try:
                from services.infrastructure.degraded import mark_degraded
                mark_degraded("database", f"integrity: {_db_state}")
            except Exception:
                pass
        if _db_state != "ok":
            logger.warning("DB integrity gate: %s", _db_state)
    except Exception as e:
        logger.warning("DB integrity gate skipped: %s", e)

    # ── Subsystem: DB migration ───────────────────────────────────────────────
    try:
        from layla.memory.db import migrate
        migrate()
        logger.info("DB migration complete")
    except Exception as e:
        logger.warning("DB migration failed: %s", e)

    # ── Recovery: reset tasks left 'running' by a prior crash (audit 7a) ───────
    try:
        from layla.memory.missions_db import reap_orphaned_tasks
        reap_orphaned_tasks()
    except Exception as e:
        logger.debug("orphaned-task reaper skipped: %s", e)

    # ── Subsystem: Tool registry ──────────────────────────────────────────────
    try:
        from layla.tools.registry import validate_tools_registry
        validate_tools_registry()
        logger.info("Tools registry validated")
    except Exception as e:
        logger.warning("Tools registry validation failed: %s", e)

    # ── Subsystem: Plugins ────────────────────────────────────────────────────
    try:
        from services.skills.plugin_loader import load_plugins
        plug_result = load_plugins(cfg)
        if plug_result["skills_added"] or plug_result["tools_added"] or plug_result.get("capabilities_added"):
            logger.info(
                "Plugins loaded: %d skills, %d tools, %d capabilities",
                plug_result["skills_added"],
                plug_result["tools_added"],
                plug_result.get("capabilities_added", 0),
            )
        for err in plug_result.get("errors", [])[:5]:
            logger.warning("Plugin error: %s", err)
    except Exception as e:
        logger.warning("Plugin load failed: %s", e)


    # ── Subsystem: Worktree cleanup ───────────────────────────────────────────
    try:
        max_age_s = int(float(cfg.get("worktree_orphan_max_age_seconds", 3600) or 3600))
        if max_age_s > 0:
            wt_root = REPO_ROOT.parent / ".layla_worktrees"
            if wt_root.exists():
                cutoff = time.time() - max_age_s
                for d in wt_root.iterdir():
                    try:
                        if not d.is_dir():
                            continue
                        if d.stat().st_mtime < cutoff:
                            shutil.rmtree(str(d), ignore_errors=True)
                    except Exception:
                        pass
    except Exception:
        pass

    # ── Subsystem: managed model server (Basalt / llama-server) ──────────────
    # Started before anything asks the model; loads in the background (progress in /health).
    if cfg.get("model_server_enabled"):
        try:
            from services.llm import model_server as _model_server

            _model_server.start(cfg)
        except Exception as e:
            logger.error("model server start failed: %s", e)

    # ── Subsystem: LLM pre-warm ───────────────────────────────────────────────
    if cfg.get("llm_prewarm_enabled", True):
        try:
            from services.llm.llm_gateway import prewarm_llm
            prewarm_llm()
            logger.info("LLM pre-warm thread started")
        except Exception as e:
            logger.warning("LLM pre-warm thread failed: %s", e)

    # ── Subsystem: Capability benchmarks ──────────────────────────────────────
    if cfg.get("benchmark_on_load"):
        def _startup_capability_benchmarks() -> None:
            try:
                from services.infrastructure.benchmark_suite import run_benchmark
                run_benchmark("embedding", "sentence_transformers", "sentence-transformers")
                run_benchmark("vector_search", "chromadb", "chromadb")
            except Exception as e:
                logger.debug("startup capability benchmarks skipped: %s", e)

        _tracked_thread(_startup_capability_benchmarks, "capability-benchmark-startup")
        logger.info("Capability benchmark startup thread started (benchmark_on_load)")

    # ── Subsystem: Embedder pre-warm ──────────────────────────────────────────
    if cfg.get("embedder_prewarm_enabled", False):
        try:
            from layla.memory.vector_store import embed
            _tracked_thread(lambda: embed("warmup"), "embed-prewarm")
            logger.info("embedder pre-warm thread started")
        except Exception as e:
            logger.warning("embedder preload failed: %s", e)

    # ── Subsystem: Embedding cache warmup ─────────────────────────────────────
    if cfg.get("embedding_cache_warmup_enabled", True):
        def _warmup_embedding_cache() -> None:
            try:
                from layla.memory.db import get_recent_learnings
                from layla.memory.vector_store import embed_batch

                learnings = get_recent_learnings(n=5000)
                texts = [
                    l.get("content") or ""
                    for l in (learnings or [])
                    if (l.get("content") or "").strip()
                ][:2000]
                if not texts:
                    return
                logger.info("embedding_cache_warmup: pre-embedding %d learnings", len(texts))
                embed_batch(texts)
                logger.info("embedding_cache_warmup: done")
            except Exception as _we:
                logger.debug("embedding_cache_warmup failed (non-critical): %s", _we)

        _tracked_thread(_warmup_embedding_cache, "embedding-cache-warmup")

    # ── Subsystem: Voice pre-warm ─────────────────────────────────────────────
    if cfg.get("voice_stt_prewarm_enabled", False):
        try:
            from services.infrastructure.stt import prewarm as stt_prewarm
            stt_prewarm()
        except Exception:
            pass
    if cfg.get("voice_tts_prewarm_enabled", False):
        try:
            from services.infrastructure.tts import prewarm as tts_prewarm
            tts_prewarm()
        except Exception:
            pass

    # ── Subsystem: Repo indexer ───────────────────────────────────────────────
    try:
        from services.workspace.repo_indexer import index_workspace_repo as _idx_repo
        _ws_root = (cfg.get("sandbox_root") or "").strip()
        if _ws_root:
            def _startup_repo_index():
                try:
                    _idx_repo(_ws_root)
                except Exception as _e:
                    try:
                        from services.infrastructure.degraded import mark_degraded
                        mark_degraded("repo_indexer", str(_e))
                    except Exception:
                        pass
            _tracked_thread(_startup_repo_index, "startup-repo-index")
    except Exception as _ri_e:
        logger.debug("startup repo_indexer skipped: %s", _ri_e)

    # ── Subsystem: Scheduler ──────────────────────────────────────────────────
    try:
        from layla.scheduler import create_scheduler
        sched = create_scheduler(cfg)
        sched.start()
        app.state.scheduler = sched
        logger.info("Scheduler started")
    except Exception as e:
        logger.warning("Scheduler not started: %s", e)

    # ── Subsystem: Discord bot (opt-in) ───────────────────────────────────────
    # Uses asyncio.run() in a daemon thread — with clean shutdown via bot.close().
    try:
        if cfg.get("discord_bot_autostart", False):
            _disc_token = (cfg.get("discord_bot_token") or "").strip()
            if _disc_token:
                _discord_bot_ref: list = []   # mutable container for shutdown access

                def _start_discord_bot():
                    try:
                        _bot_dir = str(Path(__file__).resolve().parent.parent / "discord_bot")
                        if _bot_dir not in sys.path:
                            sys.path.insert(0, _bot_dir)
                        from bot import _create_bot  # discord_bot/bot.py
                        _bot = _create_bot()
                        if _bot is None:
                            logger.warning("Discord bot: _create_bot returned None (missing py-cord?)")
                            return
                        _discord_bot_ref.append(_bot)

                        # Create a fresh event loop for this thread and run until complete.
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        try:
                            loop.run_until_complete(_bot.start(_disc_token))
                        except asyncio.CancelledError:
                            pass
                        finally:
                            # Ensure clean close: cancel remaining tasks, close bot, close loop.
                            if not _bot.is_closed():
                                loop.run_until_complete(_bot.close())
                            pending = asyncio.all_tasks(loop)
                            for t in pending:
                                t.cancel()
                            if pending:
                                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                            loop.run_until_complete(loop.shutdown_asyncgens())
                            loop.close()
                    except Exception as _bot_err:
                        logger.warning("Discord bot failed: %s", _bot_err)

                _disc_thread = _tracked_thread(_start_discord_bot, "discord-bot-autostart")
                app.state.discord_bot_thread = _disc_thread
                app.state._discord_bot_ref = _discord_bot_ref
                logger.info("Discord bot auto-start thread launched")
            else:
                logger.debug("discord_bot_autostart=true but no discord_bot_token configured")
    except Exception as _disc_err:
        logger.debug("Discord bot auto-start skipped: %s", _disc_err)

    # ── Subsystem: mDNS discovery ─────────────────────────────────────────────
    # start_service() already spawns a background thread for registration
    # to avoid EventLoopBlocked.  We wrap the *entire* startup in a daemon
    # thread so that even the Zeroconf() constructor (which may block for
    # interface enumeration on some systems) cannot stall the main startup.
    try:
        if cfg.get("mdns_enabled", True):
            def _mdns_startup():
                try:
                    from services.cluster.mdns_discovery import start_service as _mdns_start
                    if _mdns_start(cfg):
                        logger.info("mDNS discovery service started")
                    else:
                        logger.debug("mDNS discovery not started (disabled or zeroconf missing)")
                except Exception as _e:
                    logger.debug("mDNS startup failed (non-critical): %s", _e)

            _tracked_thread(_mdns_startup, "mdns-startup")
    except Exception as _mdns_err:
        logger.debug("mDNS startup skipped: %s", _mdns_err)

    # Resource Governor: initialise and start tick loop
    _governor_instance = None
    try:
        import runtime_safety as _rs_gov
        _cfg_gov = _rs_gov.load_config()
        if _cfg_gov.get("resource_governor_enabled", True):
            from services.infrastructure.resource_governor import ResourceMode, get_governor
            _governor_instance = get_governor(_cfg_gov)
            logger.info("resource governor initialised (mode: %s)", _governor_instance.mode.value)

            # Register mode-change callback to throttle scheduler, model, and workers
            _whisper_unload_timer = [None]  # mutable container for closure

            _NON_CRITICAL_JOBS = {"study_session", "reflection", "memory_consolidation",
                                  "intelligence_job", "distillation", "curiosity"}

            def _on_governor_mode_change(old_mode, new_mode):
                # 1. Scheduler throttle: pause non-critical jobs in WHISPER
                try:
                    if hasattr(app.state, "scheduler"):
                        sched = app.state.scheduler
                        if new_mode == ResourceMode.WHISPER:
                            for job_id in _NON_CRITICAL_JOBS:
                                try:
                                    sched.pause_job(job_id)
                                except Exception:
                                    pass
                        else:
                            for job_id in _NON_CRITICAL_JOBS:
                                try:
                                    sched.resume_job(job_id)
                                except Exception:
                                    pass
                except Exception as _sched_err:
                    logger.debug("governor callback scheduler throttle: %s", _sched_err)

                # 2. Model management: delayed unload in WHISPER, pre-warm in SPRINT
                try:
                    if new_mode == ResourceMode.WHISPER and old_mode != ResourceMode.WHISPER:
                        # Evict the model when the user is active ONLY if the operator opts in.
                        # WHISPER is entered on SYSTEM-WIDE input activity (input_idle=0s), so on a
                        # normal box the user touching the keyboard — even in another app — flipped
                        # Layla to WHISPER and unloaded her model 2 min later, on repeat. The header
                        # then read "No model" and every message paid a cold reload: she felt
                        # "always down". Default OFF — keep the model warm (it fits; the governor's
                        # CPU-cap / thread-count / process-priority levers still throttle her while
                        # the user is busy). Set governor_unload_model_when_user_active: true only on
                        # a box that genuinely needs the RAM back.
                        if _cfg_gov.get("governor_unload_model_when_user_active", False):
                            from services.llm.llm_gateway import schedule_idle_unload
                            _whisper_unload_timer[0] = schedule_idle_unload(
                                delay_seconds=int(_cfg_gov.get("governor_unload_grace_seconds", 120) or 120)
                            )
                    elif new_mode == ResourceMode.SPRINT:
                        # Cancel any pending unload and pre-warm model
                        if _whisper_unload_timer[0] is not None:
                            _whisper_unload_timer[0].cancel()
                            _whisper_unload_timer[0] = None
                        import threading as _thr

                        from services.llm.llm_gateway import prewarm_llm
                        _thr.Thread(target=prewarm_llm, daemon=True, name="sprint-prewarm").start()
                    elif old_mode == ResourceMode.WHISPER:
                        # Leaving WHISPER — cancel pending unload
                        if _whisper_unload_timer[0] is not None:
                            _whisper_unload_timer[0].cancel()
                            _whisper_unload_timer[0] = None
                except Exception as _model_err:
                    logger.debug("governor callback model management: %s", _model_err)

                # 3. Worker pool hint
                try:
                    from services.cluster.drone_worker import get_drone_worker
                    dw = get_drone_worker()
                    if dw and hasattr(dw, "_max_concurrent"):
                        dw._max_concurrent = _governor_instance.get_max_workers()
                except Exception:
                    pass

                logger.info("governor mode change: %s → %s", old_mode.value, new_mode.value)

            _governor_instance.on_mode_change(_on_governor_mode_change)
    except Exception as _gov_err:
        logger.debug("resource governor init skipped: %s", _gov_err)

    # System Tray: start if on Windows and enabled
    try:
        import runtime_safety as _rs_tray
        _cfg_tray = _rs_tray.load_config()
        if _cfg_tray.get("system_tray_enabled", True):
            from services.infrastructure.system_tray import start_tray
            if start_tray(_governor_instance):
                logger.info("system tray started")
    except Exception as _tray_err:
        logger.debug("system tray skipped: %s", _tray_err)

    # Phase 2: Cluster network startup
    try:
        import runtime_safety as _rs_cluster
        _cfg_cluster = _rs_cluster.load_config()
        if _cfg_cluster.get("cluster_enabled", False):
            from services.cluster.cluster_network import get_cluster_network
            _cluster_net = get_cluster_network(_cfg_cluster)
            _cluster_net.start_heartbeat()
            logger.info("cluster network started (role: %s, peers: %d)",
                        _cluster_net.role.value, len(_cluster_net.peers))
    except Exception as _cluster_err:
        logger.debug("cluster network skipped: %s", _cluster_err)

    # Phase 3: Start the cluster task workers — ONLY when clustering is actually on.
    #
    # BL-350. These were started UNCONDITIONALLY, unlike the cluster network above (gated) and node sync
    # below (gated). Neither start_drone_worker() nor DroneWorker.start() checks anything, so on every
    # single boot — cluster_enabled=false, no peers, no cluster at all — two threads spawned and polled
    # the task queue forever: drone every 5s, queen every 8s.
    #
    # They can never find work. The queue's only writer is the RECEIVING endpoint (a paired peer pushing
    # a task in), and nothing in the live tree submits to the queue: submit_task / get_task_status /
    # cancel_remote_task have zero callers. (Inference offload is a SEPARATE, now-wired path —
    # try_cluster_offload_first in llm_gateway — that does not use these task-queue workers, so gating
    # them off is still correct.) So this queue loop is shut with nothing able to enter it.
    # Verified live on the operator's box: GET /cluster/queue/stats -> {"stats":{},"pending":[],"running":[]}.
    #
    # Gating on cluster_enabled keeps the receive path intact for anyone who genuinely runs a cluster
    # (a peer's task still gets processed) while a standalone install — which is every install today —
    # stops paying two polling threads for a subsystem it is not using. On the `potato` tier this box
    # auto-tunes to, that is not free.
    try:
        import runtime_safety as _rs_workers
        if _rs_workers.load_config().get("cluster_enabled", False):
            from services.cluster.drone_worker import start_drone_worker, start_queen_worker
            start_drone_worker()
            start_queen_worker()
        else:
            logger.debug("cluster task workers not started: cluster_enabled=false")
    except Exception as _dw_err:
        logger.debug("cluster workers skipped: %s", _dw_err)

    # Phase 5A: Start knowledge watcher (auto-ingest from watched folders)
    try:
        from services.memory.knowledge_watcher import start_knowledge_watcher
        start_knowledge_watcher()
    except Exception as _kw_err:
        logger.debug("knowledge watcher skipped: %s", _kw_err)

    # Phase 5A: Start node sync (bidirectional cluster knowledge sync)
    try:
        import runtime_safety as _rs_nsync
        _cfg_nsync = _rs_nsync.load_config()
        if _cfg_nsync.get("cluster_enabled", False):
            from services.cluster.node_sync import get_node_sync
            _node_sync = get_node_sync(_cfg_nsync)
            _node_sync.start()
            logger.info("node sync started (interval=%ds)", _node_sync._sync_interval)
    except Exception as _ns_err:
        logger.debug("node sync skipped: %s", _ns_err)

    yield
    # Shutdown
    # P1-6: signal background threads to stop and join them
    _shutdown_event.set()
    try:
        from services.llm import model_server as _model_server_stop

        _model_server_stop.stop()  # only an engine Layla started; an adopted one keeps running
    except Exception as _mss_err:
        logger.debug("model server stop failed: %s", _mss_err)

    # ── Clean Discord bot shutdown ────────────────────────────────────────────
    # The bot runs in its own event loop on a dedicated thread.  We schedule
    # bot.close() *on that loop* so the `finally` block in _start_discord_bot
    # can run its full cleanup (cancel tasks, shutdown_asyncgens, close loop).
    # This must happen BEFORE we join threads, while the bot's loop is alive.
    try:
        _bot_ref = getattr(app.state, "_discord_bot_ref", None)
        if _bot_ref and len(_bot_ref) > 0:
            _bot = _bot_ref[0]
            if not _bot.is_closed() and _bot.loop and _bot.loop.is_running():
                import asyncio as _async_shutdown
                _async_shutdown.run_coroutine_threadsafe(_bot.close(), _bot.loop)
                logger.info("Discord bot close scheduled")
    except Exception as _dbot_err:
        logger.debug("Discord bot shutdown signal failed: %s", _dbot_err)

    for t in getattr(app.state, "background_threads", []):
        try:
            t.join(timeout=5)
        except Exception:
            pass
    # ST-3: give in-flight derived-memory writers (title/skills/learnings/capability) a brief chance
    # to finish before their daemon threads are killed at exit, so closing the window right after a
    # turn no longer silently drops that turn's derived memory. Bounded — never blocks exit for long.
    try:
        from services.agent.turn_commit import join_derived_writes
        _still = join_derived_writes(timeout_total=2.5)
        if _still:
            logger.info("shutdown: %d derived-memory write(s) did not finish within the budget", _still)
    except Exception as _jderr:
        logger.debug("join_derived_writes on shutdown failed: %s", _jderr)
    # Stop system tray
    try:
        from services.infrastructure.system_tray import stop_tray
        stop_tray()
    except Exception:
        pass
    # Phase 5A: Stop knowledge watcher
    try:
        from services.memory.knowledge_watcher import stop_knowledge_watcher
        stop_knowledge_watcher()
    except Exception:
        pass
    # Phase 3: Stop drone worker
    try:
        from services.cluster.drone_worker import stop_drone_worker
        stop_drone_worker()
    except Exception:
        pass
    # Stop queen worker
    try:
        from services.cluster.drone_worker import stop_queen_worker
        stop_queen_worker()
    except Exception:
        pass
    # Phase 2: Stop cluster heartbeat
    try:
        from services.cluster.cluster_network import get_cluster_network
        get_cluster_network().stop_heartbeat()
    except Exception:
        pass
    # Stop node sync
    try:
        from services.cluster.node_sync import get_node_sync
        get_node_sync().stop()
    except Exception:
        pass
    # Phase 9: Stop mDNS discovery
    try:
        from services.cluster.mdns_discovery import stop_service as _mdns_stop
        _mdns_stop()
    except Exception:
        pass
    try:
        from services.observability import log_agent_shutdown
        duration_ms = (time.time() - _start_time) * 1000
        log_agent_shutdown(duration_ms=duration_ms)
    except Exception:
        pass
    if hasattr(app.state, "scheduler"):
        app.state.scheduler.shutdown(wait=False)
    # Terminate any live subprocess workers so a child build/run doesn't outlive us (audit 2e).
    try:
        from services.infrastructure.agent_task_runner import cancel_all_workers
        _nw = cancel_all_workers()
        if _nw:
            logger.info("cancelled %d live subprocess worker(s) on shutdown", _nw)
    except Exception:
        pass
    # Checkpoint the WAL into the main DB and close this thread's connection on the way out, so
    # the -wal/-shm files don't linger large after a clean shutdown (audit 2c). Best-effort.
    try:
        from layla.memory.db_connection import _conn, close_thread_connection
        with _conn() as _db:
            _db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        close_thread_connection()
    except Exception:
        pass


app = FastAPI(
    lifespan=lifespan,
    title="Layla",
    description="Local-first AI companion and engineering agent",
    version=__version__,
)
app.add_middleware(GZipMiddleware, minimum_size=500)  # compress responses > 500 bytes

# Default browser security headers (defense-in-depth; no critical vuln relies on these).
# 'unsafe-inline' is required because index.html ships inline <script>/<style> and is served
# as a static file (no per-request nonce injection). This still blocks external script/style
# injection, framing (clickjacking), MIME-sniffing, object embeds, and base-URI hijacking.
_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "media-src 'self' blob:; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), camera=(), payment=(), microphone=(self)",
}


@app.middleware("http")
async def _security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    try:
        import runtime_safety as _rs_sec
        if _rs_sec.load_config().get("security_headers_enabled", True):
            for k, v in _SECURITY_HEADERS.items():
                response.headers.setdefault(k, v)
    except Exception:
        for k, v in _SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
    return response


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    """Safety net for any route that doesn't handle its own error: log the full
    exception server-side and return a sanitized 500 so a traceback / internal path
    never reaches the client (info disclosure)."""
    from fastapi.responses import JSONResponse as _JSONResponse

    logger.exception("unhandled error on %s %s", request.method, request.url.path)
    return _JSONResponse(
        {"error": {"message": "Internal server error.", "type": "internal_server_error"}},
        status_code=500,
    )


def _tracked_thread(target, name: str, daemon: bool = True) -> threading.Thread:
    """Start a thread and register it for clean shutdown."""
    t = threading.Thread(target=target, name=name, daemon=daemon)
    t.start()
    app.state.background_threads.append(t)
    return t

try:
    import runtime_safety as _cors_rs

    _origins = _cors_rs.load_config().get("remote_cors_origins") or []
    if isinstance(_origins, list):
        _clean_origins = [str(o).strip() for o in _origins if str(o).strip()]
        # A3c: a wildcard origin combined with credentials reflects ANY site's Origin and lets it
        # make authenticated cross-site requests. Drop "*" (keep explicit origins) so credentials
        # are only ever granted to origins the operator named.
        if "*" in _clean_origins:
            logger.warning("remote_cors_origins contains '*' — dropping it (wildcard + credentials "
                           "is unsafe); list explicit origins instead")
            _clean_origins = [o for o in _clean_origins if o != "*"]
        if _clean_origins:
            from fastapi.middleware.cors import CORSMiddleware

            app.add_middleware(
                CORSMiddleware,
                allow_origins=_clean_origins,
                allow_credentials=True,
                allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
                allow_headers=["Authorization", "Content-Type", "Accept", "X-Requested-With"],
            )
except Exception:
    pass

import runtime_safety  # noqa: E402  (module-level state paths below)

REPO_ROOT = Path(__file__).resolve().parent.parent
AGENT_DIR = Path(__file__).resolve().parent
DOCS_DIR = REPO_ROOT / "docs"
HISTORY_FILE = runtime_safety.install_state_path(REPO_ROOT / "conversation_history.json")
GOV_PATH = runtime_safety.GOV_PATH  # one owner: per-user on an installed build (approvals, audit)
PENDING_FILE = GOV_PATH / "pending.json"
AUDIT_LOG = GOV_PATH / "audit.log"

# In-memory conversation history (max 20 turns); also persisted to disk
_history: deque = deque(maxlen=20)
def _load_history() -> None:
    try:
        if not HISTORY_FILE.exists():
            return
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return
        # If any assistant message is junk or echoed instructions, clear history to avoid poisoning the prompt
        def _assistant_poison(item: dict) -> bool:
            if item.get("role") != "assistant":
                return False
            c = (item.get("content") or "").strip()
            if _is_junk_reply(c):
                return True
            c_lower = c.lower()
            if "you are layla" in c_lower and ("use the identity" in c_lower or "rules below" in c_lower):
                return True
            if c.startswith("[") and "you are" in c_lower:
                return True
            return False

        for item in data[-20:]:
            if _assistant_poison(item):
                _history.clear()
                HISTORY_FILE.write_text("[]", encoding="utf-8")
                return
        for item in data[-20:]:
            _history.append(item)
    except Exception as e:
        logger.debug("_load_history failed: %s", e)


def _save_history() -> None:
    try:
        # Atomic temp+replace so a crash mid-write can't truncate the history cache (low impact — SQLite
        # is the durable store — but cheap correctness).
        _tmp = HISTORY_FILE.with_name(HISTORY_FILE.name + ".tmp")
        _tmp.write_text(json.dumps(list(_history), indent=2), encoding="utf-8")
        os.replace(_tmp, HISTORY_FILE)
    except Exception as e:
        logger.debug("_save_history failed: %s", e)


def _append_history(role: str, content: str) -> None:
    _history.append({"role": role, "content": content})
    _save_history()


from shared_state import pending_file_lock as _pending_file_lock  # noqa: E402


def _pending_is_actionable(entry: dict, now_iso: str) -> bool:
    """A pending entry the user can still act on: status 'pending' and not past expiry.

    Approved/denied entries belong to the audit log, not the pending list; expired ones
    are dead. Filtering here (and self-healing the file below) keeps the approvals panel a
    short list of real decisions instead of an ever-growing wall of resolved/expired junk.
    """
    if not isinstance(entry, dict):
        return False
    if (entry.get("status") or "pending") != "pending":
        return False
    exp = entry.get("expires_at")
    if exp and isinstance(exp, str) and exp <= now_iso:  # ISO-8601 UTC strings sort chronologically
        return False
    return True


def _read_pending() -> list:
    try:
        with _pending_file_lock:
            if not PENDING_FILE.exists():
                return []
            data = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return []
            now_iso = utcnow().isoformat()
            live = [e for e in data if _pending_is_actionable(e, now_iso)]
            # Self-heal: if we filtered anything, persist the pruned list so it can't grow
            # unbounded. Also cap to the most recent 100 real pending entries as a backstop.
            if len(live) > 100:
                live = live[-100:]
            if len(live) != len(data):
                try:
                    GOV_PATH.mkdir(parents=True, exist_ok=True)
                    PENDING_FILE.write_text(json.dumps(live, indent=2), encoding="utf-8")
                except Exception as _pe:
                    logger.debug("_read_pending self-heal write failed: %s", _pe)
            return live
    except Exception as e:
        logger.debug("_read_pending failed: %s", e)
    return []


def _write_pending_list(data: list) -> None:
    with _pending_file_lock:
        GOV_PATH.mkdir(parents=True, exist_ok=True)
        PENDING_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _audit(tool: str, args_summary: str, approved_by: str, result_ok: bool) -> None:
    GOV_PATH.mkdir(parents=True, exist_ok=True)
    line = f"{utcnow().isoformat()} | {tool} | {args_summary[:80]} | {approved_by} | {'ok' if result_ok else 'fail'}\n"
    try:
        with open(str(AUDIT_LOG), "a", encoding="utf-8") as f:
            f.write(line)
    except Exception as e:
        logger.debug("_audit flat write failed: %s", e)
    try:
        from layla.memory.db import log_audit as _log_audit_sql

        _log_audit_sql(tool, args_summary, approved_by, result_ok)
    except Exception as e:
        logger.debug("_audit sqlite write failed: %s", e)


def _read_study_plans() -> list:
    try:
        from layla.memory.db import get_active_study_plans
        return get_active_study_plans()
    except Exception as e:
        logger.debug("_read_study_plans failed: %s", e)
        return []


def _read_wakeup_log() -> dict:
    try:
        from layla.memory.db import get_last_wakeup
        row = get_last_wakeup()
        return row or {}
    except Exception as e:
        logger.debug("_read_wakeup_log failed: %s", e)
        return {}


# Load history at startup
_load_history()

from routers import agent as agent_router  # noqa: E402
from routers import agents as agents_router  # noqa: E402
from routers import approvals, study  # noqa: E402
from routers import autonomous as autonomous_router  # noqa: E402
from routers import memory as memory_router  # noqa: E402
from routers import research as research_router  # noqa: E402
from routers import system as system_router
from routers import ws as ws_router
from services.memory import study_service  # noqa: E402
from shared_state import set_refs  # noqa: E402

set_refs(
    _history,
    touch_activity,
    _read_pending,
    _write_pending_list,
    _audit,
    _append_history,
    run_autonomous_study=study_service.run_autonomous_study_for_plan,
)
app.include_router(study.router)
app.include_router(system_router.router)
app.include_router(approvals.router)
app.include_router(agent_router.router)
app.include_router(agents_router.router)
app.include_router(research_router.router)
app.include_router(memory_router.router)
app.include_router(autonomous_router.router)  # /autonomous/run
from routers import aspects as aspects_router
from routers import codex as codex_router
from routers import improvements as improvements_router
from routers import journal as journal_router
from routers import plans as plans_router
from routers import projects as projects_router

app.include_router(codex_router.router)
app.include_router(aspects_router.router)
app.include_router(journal_router.router)
app.include_router(improvements_router.router)
app.include_router(projects_router.router)
app.include_router(plans_router.router)

from routers import (
    agent_tasks as agent_tasks_router,
)
from routers import (
    automation as automation_router,
)
from routers import character as character_router
from routers import (
    cluster as cluster_router,
)
from routers import (  # noqa: E402
    conversations as conversations_router,
)
from routers import (
    cross_project as cross_project_router,
)
from routers import (
    debate as debate_router,
)
from routers import (
    decisions as decisions_router,
)
from routers import (
    explain as explain_router,
)
from routers import (
    feedback as feedback_router,
)
from routers import (
    german as german_router,
)
from routers import (
    goals as goals_router,
)
from routers import (
    graph as graph_router,
)
from routers import (
    intelligence as intelligence_router,
)
from routers import (
    kits as kits_router,
)
from routers import (
    knowledge as knowledge_router,
)
from routers import (
    language as language_router,
)
from routers import (
    learned_skills as learned_skills_router,
)
from routers import (
    learning_verification as learning_verification_router,
)
from routers import (
    macros as macros_router,
)
from routers import metrics as metrics_router
from routers import (
    missions as missions_router,
)
from routers import (
    mood as mood_router,
)
from routers import (
    obsidian as obsidian_router,
)
from routers import (
    ollama_compat as ollama_compat_router,
)
from routers import (
    onboarding as onboarding_router,
)
from routers import (
    openai_compat as openai_compat_router,
)
from routers import (
    operating_manual as operating_manual_router,
)
from routers import (
    pairing as pairing_router,
)
from routers import (
    plugins as plugins_router,
)
from routers import (
    search as search_router,
)
from routers import (
    session as session_router,
)
from routers import (
    settings as settings_router,
)
from routers import (
    setup_profiles as setup_profiles_router,
)
from routers import (
    sync as sync_router,
)
from routers import (
    timeline as timeline_router,
)
from routers import (
    tools_history as tools_history_router,
)
from routers import (
    vision as vision_router,
)
from routers import (
    voice as voice_router,
)
from routers import (
    workspace as workspace_router,
)
from routers import (
    world_state as world_state_router,
)

app.include_router(settings_router.router)
app.include_router(session_router.router)
app.include_router(conversations_router.router)
app.include_router(knowledge_router.router)
app.include_router(workspace_router.router)
app.include_router(openai_compat_router.router)
app.include_router(ollama_compat_router.router)
app.include_router(missions_router.router)
app.include_router(voice_router.router)
app.include_router(tools_history_router.router)  # Phase 0.2: tool call history
app.include_router(search_router.router)  # Phase 1.4: global smart search
app.include_router(obsidian_router.router)  # Phase 5.1: Obsidian vault connector
app.include_router(german_router.router)           # Item #10: German language learning mode
app.include_router(language_router.router)         # BL-220: generalized multi-language tutor
app.include_router(agent_tasks_router.router)      # Background task resume + plan execution
app.include_router(sync_router.router)             # Multi-device sync via Syncthing
app.include_router(pairing_router.router)          # Phase 9: mDNS discovery + device pairing + cluster
app.include_router(cluster_router.router)          # Phase 2: Cluster task dispatch + sync + pairing
app.include_router(onboarding_router.router)       # Phase 4: Onboarding interview
app.include_router(setup_profiles_router.router)   # W-S: intent-driven Setup & Profiles
app.include_router(kits_router.router)             # BL-156: kit marketplace
app.include_router(cross_project_router.router)    # BL-232: cross-project reasoning
app.include_router(macros_router.router)           # BL-231: workflow recorder & macro engine
app.include_router(decisions_router.router)        # BL-235: decision memory
app.include_router(timeline_router.router)         # BL-234: temporal memory timeline
app.include_router(automation_router.router)       # BL-233: event-driven automation
app.include_router(explain_router.router)          # BL-237: explainable reasoning mode
app.include_router(learned_skills_router.router)   # BL-238: skill acquisition from tasks
app.include_router(world_state_router.router)      # BL-241: world state model
app.include_router(operating_manual_router.router) # BL-236: personal operating manual
app.include_router(feedback_router.router)         # BL-242: learning from feedback
app.include_router(goals_router.router)            # BL-240: goals proactive progress
app.include_router(plugins_router.router)          # BL-239: plugin SDK (scaffold/validate)
app.include_router(vision_router.router)           # BL-230: visual understanding (VLM/OCR)
app.include_router(learning_verification_router.router)  # BL-192: learning verification pipeline
app.include_router(mood_router.router)             # BL-190: emotional presence
app.include_router(graph_router.router)            # Knowledge-graph viewer: read-only entities + relationships
app.include_router(intelligence_router.router)     # AirLLM, compression, prompt optimizer, KB builder
app.include_router(debate_router.router)            # Multi-aspect debate/council/tribunal engine
app.include_router(metrics_router.router)           # Phase 3: Observability metrics endpoint
app.include_router(character_router.router)         # Character Lab: aspect customization + tutorial
app.include_router(ws_router.router)                # Phase 7A: WebSocket real-time communication

if DOCS_DIR.exists():
    app.mount("/docs", StaticFiles(directory=str(DOCS_DIR)), name="docs")


@app.get("/values.md", include_in_schema=False)
def serve_values_md():
    """Serve repo-root VALUES.md for Web UI / onboarding links (local-first framing)."""
    p = REPO_ROOT / "VALUES.md"
    if not p.is_file():
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
    return FileResponse(str(p), media_type="text/markdown; charset=utf-8")


_UI_DIR = (AGENT_DIR / "ui").resolve()


class _RevalidatedStaticFiles(StaticFiles):
    """UI assets: always revalidate (ETag -> cheap 304). They were sent with no Cache-Control, so browsers
    cached them heuristically and kept running OLD css/js after an update while index.html (no-store) was
    new — live: a fixed stylesheet still rendered the old layout until the browser cache expired."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


if _UI_DIR.is_dir():
    app.mount("/layla-ui", _RevalidatedStaticFiles(directory=str(_UI_DIR)), name="layla_ui_assets")


@app.get("/sw.js", include_in_schema=False)
def serve_service_worker():
    """PWA service worker (offline-friendly UI assets)."""
    p = _UI_DIR / "sw.js"
    if not p.is_file():
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
    return FileResponse(str(p), media_type="application/javascript; charset=utf-8")


# â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€
# Â§16 Remote: auth and endpoint allowlist (production-safe, minimal)
# â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€
def _remote_allowed_paths(cfg: dict) -> list[str]:
    """Derive allowlist from remote_mode if remote_allow_endpoints not set."""
    explicit = cfg.get("remote_allow_endpoints") or []
    if isinstance(explicit, list) and len(explicit) > 0:
        return [str(p).strip() for p in explicit if p]
    mode = (cfg.get("remote_mode") or "observe").strip().lower()
    if mode == "interactive":
        return [
            "/wakeup",
            "/project_discovery",
            "/health",
            "/health/",
            "/agent",
            "/v1/chat/completions",
            "/learn/",
            "/memories",
            "/schedule",
            "/conversations",
            "/local_access_info",
            "/ui",
            "/projects",
            "/session/export",
            "/session/",
            "/compact",
            "/ctx_viz",
            "/audit",
            "/learnings",
            "/system_export",
            "/values.md",
            "/settings",
            "/setup_status",
            "/setup/models",
            "/setup/download",
            "/setup/auto",
            # NOTE: /approve is intentionally NOT remote-allowlisted — approving a pending executes a
            # guarded tool, so it is gated to the direct local operator (routers/approvals.py
            # _require_local). /pending is read-only listing and stays reachable.
            "/pending",
            "/doctor",
            "/usage",
            "/undo",
            "/version",
            "/knowledge/",
            "/workspace/",
            "/plan/",
            "/plans",
            "/skill_packs",
            "/remote/",
            "/codex/",
            "/research_mission",
            "/voice/",
            "/agents/",
            "/execute_plan",
            "/manifest.json",
            "/sw.js",
            "/layla-ui",
            "/update/",
        ]
    return ["/wakeup", "/project_discovery", "/health"]


def _is_localhost(host: str | None) -> bool:
    if not host:
        return True
    h = (host or "").strip().lower()
    return h in ("127.0.0.1", "localhost", "::1", "::ffff:127.0.0.1", "testclient")


@app.middleware("http")
async def remote_auth_middleware(request: Request, call_next):
    """When remote_enabled: require Bearer token for non-localhost; enforce endpoint allowlist."""
    try:
        import runtime_safety
        cfg = runtime_safety.load_config()
        if not cfg.get("remote_enabled"):
            # DNS-rebinding defense (applies in the default local-only mode): a malicious page can
            # resolve its own hostname to 127.0.0.1 and reach this tool-executing API. Reject any Host
            # header that isn't a known-local name. (remote_enabled=True is the explicit opt-in that
            # allows a configured external host, handled below.)
            _rh = (request.headers.get("host") or "").strip().lower()
            if _rh.startswith("["):            # [ipv6]:port
                _hn = _rh.split("]", 1)[0].lstrip("[")
            elif _rh.count(":") == 1:          # host:port
                _hn = _rh.rsplit(":", 1)[0]
            else:                              # bare host or bare ipv6
                _hn = _rh
            _allowed_hosts = {"127.0.0.1", "localhost", "::1", "::ffff:127.0.0.1", "testserver", "testclient", ""}
            _ch = str(os.getenv("LAYLA_HOST", "") or cfg.get("host", "")).strip().lower()
            if _ch:
                _allowed_hosts.add(_ch)
            if _hn not in _allowed_hosts:
                from starlette.responses import JSONResponse as _JR
                return _JR({"error": "host_not_allowed", "detail": "unrecognized Host header"}, status_code=400)
            return await call_next(request)
    except Exception:
        return await call_next(request)

    # Trust loopback ONLY for a direct connection. A tunnel (cloudflared/ngrok)
    # forwards internet traffic from 127.0.0.1, so a bare loopback check would
    # exempt every remote request. real_client_ip flags forwarded requests and
    # returns the true client IP for allowlist/rate-limit/audit.
    from services.safety.auth import real_client_ip, require_auth_always
    _socket_host = request.client.host if request.client else None
    client_host, _via_proxy = real_client_ip(request.headers, _socket_host)
    # Loopback is exempt only for a direct connection, and only when the operator
    # has not opted into require-auth-always (which closes header-stripping
    # forwarders like `ssh -R` / socat that arrive on loopback with no headers).
    if _is_localhost(client_host) and not _via_proxy and not require_auth_always(cfg):
        return await call_next(request)

    # Extract bearer token from Authorization header
    req_path = (request.url.path or "").strip()
    req_method = request.method
    # Security (BL-026): audit is ON by default whenever remote access is enabled — you
    # don't expose the agent through a tunnel without a trail. The explicit
    # tunnel_audit_enabled flag can additionally force it on for local. (The old code read
    # the flag alone, so the "activates when remote_enabled" comment was a lie: remote
    # could run with no audit.)
    _audit_enabled = bool(cfg.get("tunnel_audit_enabled", False)) or bool(cfg.get("remote_enabled", False))
    auth = (request.headers.get("Authorization") or "").strip()
    bearer_token = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""

    # Unified auth check (shared with WebSocket path; localhost already handled above)
    from services.safety.auth import check_auth

    _auth_ok, _deny_detail = check_auth(bearer_token, client_host or "", cfg)

    if not _auth_ok:
        if _audit_enabled:
            try:
                from services.governance.tunnel_audit import log_access
                log_access(client_host or "", req_path, req_method, None, "deny", detail=_deny_detail)
            except Exception:
                pass
        _status = 403 if _deny_detail == "no auth configured" else 401
        return JSONResponse(
            {"ok": False, "error": "unauthorized", "detail": _deny_detail},
            status_code=_status,
        )

    # Endpoint allowlist — REMOTE callers only.
    #
    # This list exists to shrink the surface exposed through a TUNNEL; its own denial says
    # "not allowed for remote mode". A DIRECT loopback caller is not remote, and applying it
    # to them turned "enable remote access" into a ONE-WAY DOOR: following the refusal
    # message's own remedy (rotate a tunnel token, then enable) left the operator with
    # GET /ui/ + valid Bearer -> 403, POST /settings + valid Bearer -> 403 — unable to load
    # the app OR to turn the flag back off. Only /health answered. Recovery meant hand-editing
    # runtime_config.json. The middleware was conflating two different questions: "must this
    # caller present a token?" (require_auth_always — still enforced above, deliberately, so a
    # header-stripping forwarder like `ssh -R`/socat arriving on loopback cannot walk in
    # unauthenticated) and "is this caller remote, and therefore restricted?" — which is what
    # this allowlist answers, and which a direct local connection answers NO to.
    #
    # The trade, stated plainly: a loopback forwarder that ALREADY holds a valid token now
    # reaches non-allowlisted endpoints. It had to defeat authentication first, so the
    # allowlist was a thin second layer in that scenario — and its cost was locking the real
    # operator out of their own machine, which is the failure this whole slice exists to stop.
    _direct_local = bool(_is_localhost(client_host)) and not _via_proxy
    allowed = _remote_allowed_paths(cfg)
    path = req_path
    ok = _direct_local or any(
        path == p or path.startswith(p.rstrip("/") + "/") or path == p.rstrip("/") for p in allowed
    )
    if not ok:
        if _audit_enabled:
            try:
                import hashlib as _hl

                from services.governance.tunnel_audit import log_access
                _tid = _hl.sha256(bearer_token.encode()).hexdigest()[:8] if bearer_token else "none"
                log_access(client_host or "", req_path, req_method, _tid, "deny", detail="endpoint not allowed")
            except Exception:
                pass
        return JSONResponse(
            {"ok": False, "error": "forbidden", "detail": "Endpoint not allowed for remote mode."},
            status_code=403,
        )

    # Audit: successful access
    if _audit_enabled:
        try:
            import hashlib as _hl

            from services.governance.tunnel_audit import log_access
            _tid = _hl.sha256(bearer_token.encode()).hexdigest()[:8] if bearer_token else "none"
            log_access(client_host or "", req_path, req_method, _tid, "allow")
        except Exception:
            pass

    return await call_next(request)


@app.middleware("http")
async def remote_rate_limit_middleware(request: Request, call_next):
    """When remote_enabled: cap requests per minute per client IP (non-localhost only)."""
    try:
        import runtime_safety

        cfg = runtime_safety.load_config()
        if not cfg.get("remote_enabled"):
            return await call_next(request)
    except Exception:
        return await call_next(request)
    from services.safety.auth import real_client_ip, require_auth_always
    _socket_host = request.client.host if request.client else None
    client_host, _via_proxy = real_client_ip(request.headers, _socket_host)
    if _is_localhost(client_host) and not _via_proxy and not require_auth_always(cfg):
        return await call_next(request)
    try:
        lim = int(float(cfg.get("remote_rate_limit_per_minute", 100)))
    except (TypeError, ValueError):
        lim = 100
    try:
        from services.infrastructure.remote_rate_limit import check_rate_limit

        ok, reason = check_rate_limit(client_host or "unknown", lim)
        if not ok:
            return JSONResponse(
                {
                    "ok": False,
                    "error": reason,
                    "detail": "Too many requests from this address. Try again in a minute.",
                },
                status_code=429,
            )
    except Exception:
        pass
    return await call_next(request)


@app.middleware("http")
async def cross_site_middleware(request: Request, call_next):
    """Another website must not drive Layla through the operator's browser (services/safety/origin_guard.py)."""
    from services.safety.origin_guard import cross_site_reason, outside_peer_reason
    try:
        import runtime_safety
        cfg = runtime_safety.load_config()
    except Exception:
        cfg = {}  # the check itself needs no config, so a broken one must not switch it off
    outside = outside_peer_reason(request.client.host if request.client else None, cfg)
    if outside:
        logger.warning("refused a %s", outside)
        return JSONResponse({"ok": False, "error": "remote_access_off",
                             "detail": "Remote access is off, so only this computer can use Layla."}, status_code=403)
    reason = cross_site_reason(request.method, request.url.path, request.headers, cfg)
    if reason:
        logger.warning("refused a %s to %s %s from origin %r", reason, request.method, request.url.path,
                       request.headers.get("origin") or "")
        return JSONResponse({"ok": False, "error": "cross_site_request",
                             "detail": "Another website tried to use Layla through this browser. The request was refused."},
                            status_code=403)
    return await call_next(request)


@app.middleware("http")
async def trace_id_middleware(request: Request, call_next):
    """Optional: add X-Trace-Id to responses for debugging. Propagate from request or generate new."""
    try:
        response = await call_next(request)
    except RuntimeError as e:
        # The browser left before the reply started (a font still loading as the page closes). This is the outermost
        # middleware, so it is the one place to end such a request without logging a server error.
        if str(e) == "No response returned." and await request.is_disconnected():
            return Response(status_code=499)
        raise
    try:
        import runtime_safety
        cfg = runtime_safety.load_config()
        if not cfg.get("trace_id_enabled"):
            return response
    except Exception:
        return response
    trace_id = (request.headers.get("X-Trace-Id") or "").strip() or str(uuid.uuid4())
    if getattr(response, "headers", None) is not None:
        response.headers["X-Trace-Id"] = trace_id
    return response


# â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€â"€
@app.get("/manifest.json")
def manifest():
    """PWA manifest."""
    manifest_file = AGENT_DIR / "ui" / "manifest.json"
    if manifest_file.exists():
        try:
            return JSONResponse(json.loads(manifest_file.read_text(encoding="utf-8")))
        except Exception:
            pass
    return JSONResponse({"name": "Layla", "short_name": "Layla", "start_url": "/ui", "display": "standalone"})


_UI_NO_CACHE = {"Cache-Control": "no-store"}


@app.get("/ui", response_class=HTMLResponse)
def ui_rich():
    touch_activity()
    ui_file = (AGENT_DIR / "ui" / "index.html").resolve()
    if ui_file.is_file():
        try:
            return HTMLResponse(ui_file.read_text(encoding="utf-8"), headers=_UI_NO_CACHE)
        except Exception as e:
            logger.warning("ui file read failed: %s", e)
    logger.warning("Serving fallback _INLINE_UI (file missing or unreadable): %s", ui_file)
    return HTMLResponse(_INLINE_UI, headers=_UI_NO_CACHE)


# Root serves the same full UI as /ui so chat works identically (no stale inline copy)
@app.get("/", response_class=HTMLResponse)
def ui_root():
    touch_activity()
    ui_file = (AGENT_DIR / "ui" / "index.html").resolve()
    if ui_file.is_file():
        try:
            return HTMLResponse(ui_file.read_text(encoding="utf-8"), headers=_UI_NO_CACHE)
        except Exception as e:
            logger.warning("ui file read failed: %s", e)
    logger.warning("Serving fallback _INLINE_UI (file missing or unreadable): %s", ui_file)
    return HTMLResponse(_INLINE_UI, headers=_UI_NO_CACHE)


_INLINE_UI = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Layla</title></head><body>
<h2>Layla UI unavailable</h2>
<p>The UI file <code>agent/ui/index.html</code> could not be read. Check that the file exists and the server has read access.</p>
</body></html>"""


