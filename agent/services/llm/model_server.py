"""Managed model server: Layla starts the inference engine itself (Basalt or llama.cpp's llama-server).

Models newer than the bundled llama-cpp-python (Qwen4 ``qwen4exp``) run in a separate engine. Without this the
operator had to start that engine by hand before Layla, in the right way (CUDA 13 DLLs on PATH, grammar support
on, thinking off), and a forgotten step looked like a broken assistant. With ``model_server_enabled`` Layla:

- starts the engine at startup (or adopts one already answering on the port),
- points inference at it (``runtime_safety.load_config`` derives ``llama_server_url`` / ``remote_model_name`` /
  ``n_ctx`` from these keys - one owner),
- reports it in ``/health`` (starting / ready / exited with the log tail),
- stops it on shutdown (only one it started itself).

Config keys (``runtime_safety`` defaults): ``model_server_enabled``, ``model_server_engine`` ("basalt" |
"llama_server"), ``model_server_dir`` (Basalt's unpacked release folder, or llama-server's folder),
``model_server_model`` (the .basalt pack or .gguf), ``model_server_port``, ``model_server_context``,
``model_server_alias``, ``model_server_kv``, ``model_server_ram_reserve_mib``, ``model_server_ram_budget_gib``, ``model_server_start_timeout_seconds``.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger("layla")

_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_log_path: Path | None = None
_state: dict[str, Any] = {"status": "disabled"}


def _data_dir() -> Path:
    base = os.environ.get("LAYLA_DATA_DIR") or str(Path.home() / ".layla")
    d = Path(base).expanduser().resolve() / "model_server"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _port(cfg: dict) -> int:
    try:
        return int(cfg.get("model_server_port") or 8090)
    except (TypeError, ValueError):
        return 8090


def answering_model(cfg: dict) -> tuple[str, bool | None]:
    """(name, on disk) of the model that answers: the managed server's, else a remote server's (on disk is
    None, not ours to see), else the in-process GGUF."""
    if cfg.get("model_server_enabled"):
        raw = str(cfg.get("model_server_model") or "").strip()
        return (Path(raw).name, Path(raw).expanduser().exists()) if raw else ("", False)
    if cfg.get("llama_server_url"):
        return str(cfg.get("remote_model_name") or ""), None
    import runtime_safety

    name = Path(str(cfg.get("model_filename") or "")).name
    return name, bool(name) and runtime_safety.is_valid_gguf(runtime_safety.resolve_model_path(cfg))


def server_url(cfg: dict) -> str:
    return f"http://127.0.0.1:{_port(cfg)}"


def _health(cfg: dict, timeout: float = 3.0) -> tuple[bool, dict]:
    """(ready, payload). Basalt answers 503 while loading when health-loading is 503; llama-server answers 503 too."""
    try:
        with urllib.request.urlopen(server_url(cfg) + "/health", timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            try:
                data = json.loads(body) if body.strip() else {}
            except json.JSONDecodeError:
                data = {}
            loaded = data.get("loaded", True) if isinstance(data, dict) else True
            return (r.status == 200 and loaded is not False), (data if isinstance(data, dict) else {})
    except urllib.error.HTTPError as e:
        try:
            return False, json.loads(e.read().decode("utf-8", "replace") or "{}")
        except Exception:
            return False, {}
    except Exception:
        return False, {}


def _ram_budget_gib(cfg: dict) -> int:
    """GiB of experts Basalt may keep in RAM; 0 lets Basalt decide. Capped to what this machine can spare."""
    try:
        want = int(cfg.get("model_server_ram_budget_gib", 4) or 0)
    except (TypeError, ValueError):
        want = 4
    if want <= 0:
        return 0
    try:
        import psutil

        avail = psutil.virtual_memory().available / 2**30
    except Exception:
        return want
    # Basalt keeps its own floor (~4.5 GiB: host buffers + file cache for experts read from the SSD) and the
    # guard's reserve; leave 4 GiB more for the rest of Layla. Too large a budget is refused at start.
    spare = int(avail - 4.5 - int(cfg.get("model_server_ram_reserve_mib") or 2048) / 1024 - 4)
    if spare < want:
        logger.warning("model server: only %.1f GiB RAM available; expert RAM budget %d GiB instead of %d",
                       avail, max(spare, 0), want)
    return max(1, min(want, spare)) if spare >= 1 else 0


_help_cache: dict[tuple[str, float], str] = {}


def _supports_flag(exe: Path, flag: str) -> bool:
    """True when ``exe --help`` lists ``flag``. Cached per binary (path + mtime); any failure means no."""
    try:
        key = (str(exe.resolve()), exe.stat().st_mtime)
    except OSError:
        return False
    if key not in _help_cache:
        try:
            r = subprocess.run([str(exe), "--help"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=20, cwd=str(exe.parent),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _help_cache[key] = (r.stdout or "") + (r.stderr or "")
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning("model server: could not read %s --help: %s", exe, e)
            _help_cache[key] = ""
    text = _help_cache[key]
    return any(tok == flag or tok.startswith(flag + ",") or tok.startswith(flag + "=")
               for tok in text.replace("\t", " ").split())


def build_command(cfg: dict) -> tuple[list[str], dict[str, str], Path]:
    """Return (argv, env, cwd) for the configured engine. Raises ValueError with an operator-facing reason."""
    engine = str(cfg.get("model_server_engine") or "basalt").strip().lower()
    root = Path(str(cfg.get("model_server_dir") or "")).expanduser()
    model = Path(str(cfg.get("model_server_model") or "")).expanduser()
    if not str(cfg.get("model_server_dir") or "").strip() or not root.is_dir():
        raise ValueError(f"model_server_dir is not a folder: {root}")
    if not str(cfg.get("model_server_model") or "").strip() or not model.is_file():
        raise ValueError(f"model_server_model is not a file: {model}")
    port, ctx = _port(cfg), int(cfg.get("model_server_context") or 8192)
    alias = str(cfg.get("model_server_alias") or "layla")
    env = dict(os.environ)
    exe_suffix = ".exe" if sys.platform == "win32" else ""
    if engine == "basalt":
        exe = root / "bin" / f"basalt{exe_suffix}"
        if not exe.is_file():
            raise ValueError(f"Basalt not found at {exe} (model_server_dir must be the unpacked release folder)")
        cuda = root / "cuda"
        if cuda.is_dir():  # the CUDA 13 runtime Basalt links against, when not installed system-wide
            env["PATH"] = str(cuda) + os.pathsep + env.get("PATH", "")
        conf = {
            "version": 2,
            # gbnf-grammar on: Layla constrains every tool decision with a grammar (off -> HTTP 400).
            # health-loading 503: "ready" means the model answers, not that the process is up.
            "server": {"port": port, "host": "127.0.0.1", "gbnf-grammar": "on", "health-loading": "503"},
            "models": [{"model": str(model.resolve()), "alias": alias, "gpu": 0,
                        "kv": str(cfg.get("model_server_kv") or "int8"), "max-context": ctx,
                        "reasoning-effort": "none",
                        # Basalt's RAM guard refuses requests below this much free RAM.
                        "ram-reserve-mib": int(cfg.get("model_server_ram_reserve_mib") or 2048)}],
        }
        # Basalt sizes its RAM expert tier so that EXACTLY the reserve stays free, so any later growth elsewhere
        # (Layla loading Whisper / the embedder / a vision model, a browser) trips the guard and every request
        # fails "RAM low ... request stopped" - live, 147 in a row; raising the reserve only moved the line. A
        # fixed expert budget leaves real headroom instead (4 GiB on Qwen4: same tok/s, ~4 GB over the guard).
        budget = _ram_budget_gib(cfg)
        if budget:
            conf["models"][0]["resident-budget-gib"] = budget
        cp = _data_dir() / "basalt_config.json"
        cp.write_text(json.dumps(conf, indent=2), encoding="utf-8")
        return [str(exe), "serve", "--config", str(cp)], env, root
    if engine in ("llama_server", "llama-server", "llama.cpp"):
        exe = root / f"llama-server{exe_suffix}"
        if not exe.is_file():
            exe = root / "bin" / f"llama-server{exe_suffix}"
        if not exe.is_file():
            raise ValueError(f"llama-server not found in {root}")
        # No -ngl: llama-server's own default (-ngl auto with --fit on) sizes the GPU share to free VRAM and
        # keeps MoE expert weights in RAM when the model is bigger than the card. MEASURED: "-ngl 999" forced
        # all of Qwen4-35B-A3B Q4_K_M onto a 16 GB card: 7 tok/s and a 42 s cold start.
        argv = [str(exe), "-m", str(model.resolve()), "--host", "127.0.0.1", "--port", str(port), "-c", str(ctx),
                "--reasoning", "off"]
        # gpt-oss / jinx ignore "--reasoning off" and still write hidden reasoning before every reply. MEASURED
        # on b13132, jinx-20b, "say hi": ~200 hidden tokens, TTFT median 3.55 s; with --reasoning-budget 0:
        # 0 reasoning chars, 0.69 s. Older builds lack the flag and refuse to start with it, so only when listed.
        if _supports_flag(exe, "--reasoning-budget"):
            argv += ["--reasoning-budget", "0"]
        return argv + ["--alias", alias, "--jinja"], env, exe.parent
    raise ValueError(f"model_server_engine must be 'basalt' or 'llama_server', not {engine!r}")


_job_handle = None  # Windows Job Object holding the engine's process tree (kept open for Layla's lifetime)


def _bind_to_layla_lifetime(pid: int) -> bool:
    """Windows: put the engine (and every process it starts) in a kill-on-close Job Object, so closing the Layla
    window - which ends Python without running shutdown - also ends the engine instead of leaving it holding
    ~15 GB of VRAM. Elsewhere this is a no-op (stop() still runs on a normal shutdown)."""
    global _job_handle
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class _Ext(ctypes.Structure):
            _fields_ = [("Basic", _Basic), ("Io", _Io), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        job = k32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = _Ext()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(wintypes.HANDLE(job))
            return False
        proc = k32.OpenProcess(0x0100 | 0x0001, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        ok = bool(proc) and bool(k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(proc)))
        if proc:
            k32.CloseHandle(wintypes.HANDLE(proc))
        if not ok:
            k32.CloseHandle(wintypes.HANDLE(job))
            return False
        _job_handle = job
        return True
    except Exception as e:
        logger.debug("model server job object unavailable: %s", e)
        return False


def _tail(n: int = 15) -> str:
    try:
        if _log_path and _log_path.exists():
            return "\n".join(_log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except Exception:
        pass
    return ""


def start(cfg: dict, *, wait: bool = False) -> dict:
    """Start (or adopt) the configured engine. Non-blocking unless ``wait``; progress is in ``status()``."""
    global _proc, _log_path
    if not cfg.get("model_server_enabled"):
        _state.update(status="disabled")
        return status(cfg)
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return status(cfg)
        ready, _ = _health(cfg)
        if ready:
            _state.update(status="ready", adopted=True, url=server_url(cfg), since=time.time())
            logger.info("model server already running at %s - using it", server_url(cfg))
            return status(cfg)
        try:
            argv, env, cwd = build_command(cfg)
        except ValueError as e:
            _state.update(status="misconfigured", error=str(e))
            logger.error("model server not started: %s", e)
            return status(cfg)
        _log_path = _data_dir() / "server.log"
        logf = open(_log_path, "w", encoding="utf-8", errors="replace")  # noqa: SIM115 - lives with the process
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            _proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=logf, stderr=subprocess.STDOUT,
                                     creationflags=flags)
        except OSError as e:
            _state.update(status="failed", error=f"could not start {argv[0]}: {e}")
            logger.error("model server failed to start: %s", e)
            return status(cfg)
        if not _bind_to_layla_lifetime(_proc.pid) and sys.platform == "win32":
            logger.warning("model server is not tied to Layla's process: closing Layla's window may leave it running")
        _state.update(status="starting", adopted=False, url=server_url(cfg), since=time.time(), pid=_proc.pid,
                      error=None, engine=str(cfg.get("model_server_engine") or "basalt"))
        logger.info("model server starting (%s, pid %d, log %s)", _state["engine"], _proc.pid, _log_path)
    t = threading.Thread(target=_watch, args=(cfg,), daemon=True, name="model-server-watch")
    t.start()
    if wait:
        # Not t.join(): the watcher outlives readiness to report a later crash, so joining it always ran the
        # whole timeout (10 minutes for an engine that was ready in 8 s).
        wait_until_ready(cfg, timeout=float(cfg.get("model_server_start_timeout_seconds") or 600) + 5)
    return status(cfg)


def _watch(cfg: dict) -> None:
    deadline = time.time() + float(cfg.get("model_server_start_timeout_seconds") or 600)
    while time.time() < deadline:
        p = _proc
        if p is None:
            return
        if p.poll() is not None:
            _state.update(status="exited", exit_code=p.returncode, error="the model server stopped while loading",
                          log_tail=_tail())
            logger.error("model server exited with code %s while loading:\n%s", p.returncode, _tail())
            return
        ready, data = _health(cfg)
        if ready:
            _state.update(status="ready", ready_after_s=round(time.time() - _state.get("since", time.time()), 1))
            logger.info("model server ready at %s after %.1fs", server_url(cfg), _state["ready_after_s"])
            break
        if isinstance(data, dict) and data.get("progress") is not None:
            _state["progress"] = data.get("progress")
        time.sleep(2)
    else:
        _state.update(status="timeout", error="the model server did not become ready in time", log_tail=_tail())
        logger.error("model server not ready after %ss:\n%s", cfg.get("model_server_start_timeout_seconds"), _tail())
        return
    while True:  # after ready: report a crash instead of silently failing every request
        p = _proc
        if p is None:
            return
        if p.poll() is not None:
            if _state.get("status") != "stopped":
                _state.update(status="exited", exit_code=p.returncode, error="the model server stopped",
                              log_tail=_tail())
                logger.error("model server exited with code %s:\n%s", p.returncode, _tail())
            return
        time.sleep(5)


def status(cfg: dict | None = None) -> dict:
    out = dict(_state)
    if cfg is not None and cfg.get("model_server_enabled") and out.get("status") in ("ready", "starting"):
        out["url"] = server_url(cfg)
    return out


def stop() -> None:
    """Stop the engine Layla started (never one it adopted)."""
    global _proc
    with _lock:
        p, _proc = _proc, None
    if p is None or p.poll() is not None:
        return
    _state.update(status="stopped")
    try:
        import psutil

        for c in psutil.Process(p.pid).children(recursive=True):
            c.kill()
    except Exception:
        pass
    try:
        p.terminate()
        p.wait(timeout=20)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
    logger.info("model server stopped")


def wait_until_ready(cfg: dict, timeout: float = 300.0) -> bool:
    """Block while the managed engine is still loading (a request sent during the ~15 s load would otherwise fail
    with "Is the model server running?"). True when ready; False at once if it failed, or after ``timeout``."""
    if not cfg.get("model_server_enabled"):
        return True
    end = time.time() + timeout
    while time.time() < end:
        st = _state.get("status")
        if st == "ready":
            return True
        if st not in ("starting",):
            return False
        time.sleep(0.5)
    return False
