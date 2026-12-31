"""Tool implementations — domain: system."""
from __future__ import annotations

import logging
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from layla.tools.sandbox_core import (
    # _SHELL_BLOCKLIST intentionally NOT imported: this module no longer enforces a blocklist of its
    # own. P13-D deleted the weaker duplicate that lived here (it allowed cmd.exe and falsely blocked
    # innocent names ending in a blocked token) in favour of failing closed, because two copies of one
    # security rule drift and the weaker copy silently wins. shell_runner._cmd_blocked is the single
    # owner. Re-adding this import is the first step back toward the bug.
    # (Seven further names below are imported-but-unused and predate that change; left alone rather
    # than swept, since they may serve as re-exports and that is not this criterion's scope.)
    _SHELL_INJECTION_WARN,
    _SHELL_NETWORK_DENYLIST,
    _agent_registry_dir,
    _check_read_freshness,
    _clear_read_freshness,
    _effective_sandbox,
    _get_sandbox,
    _maybe_file_checkpoint,
    _set_read_freshness,
    _shell_executable_base,
    _write_file_limits,
    inside_sandbox,
    shell_command_is_safe_whitelisted,
    shell_command_line,
)

logger = logging.getLogger("layla")

# Injected by layla.tools.registry with the assembled TOOLS dict (same object in every module).
TOOLS: dict = {}
def shell(argv: list, cwd: str) -> dict:
    if not argv:
        return {"ok": False, "error": "Empty command"}
    base = _shell_executable_base(argv)
    if base in _SHELL_NETWORK_DENYLIST:
        return {"ok": False, "error": f"command blocked by network denylist: {base}"}
    line = shell_command_line(argv)
    import re
    inj_warn = None
    if not shell_command_is_safe_whitelisted(argv):
        for pat in _SHELL_INJECTION_WARN:
            if re.search(pat, line):
                inj_warn = "potential command injection detected — operator review recommended"
                break
    try:
        from services.sandbox.shell_runner import run_shell_argv

        cwd_path = Path(cwd)
        out = run_shell_argv(list(argv or []), cwd_path, inside_sandbox_check=inside_sandbox)
        if inj_warn and isinstance(out, dict) and out.get("ok"):
            out = {**out, "warning": inj_warn, "risk_level": "high"}
        return out
    except Exception as e:
        # FAIL CLOSED. This used to fall back to running the command directly behind a second,
        # weaker blocklist — a stale copy of a rule that services/sandbox/shell_runner.py already
        # implements correctly. The copy was broken in BOTH directions, verified by measurement:
        #
        #   cmd.exe / powershell.exe / reg.exe / taskkill.exe / C:\Windows\System32\cmd.exe
        #       -> ALLOWED. It matched `cmd == blocked or cmd.endswith(blocked)` against a blocklist
        #          written in bare names ("cmd", "powershell"), and "cmd.exe".endswith("cmd") is
        #          False. On Windows — the platform where these matter — every blocked interpreter
        #          walked straight through.
        #   mydd / myreg / addsc / procdd
        #       -> BLOCKED. `endswith` also caught innocent names that merely end in a blocked token.
        #
        # 5 bypasses and 4 false blocks out of 14 probe cases. It was additionally weaker than the
        # real runner in ways no amount of fixing this line would close: no network denylist, no
        # allowlist enforcement, no trailing-dot/space normalisation (`rm.exe.` resolves to rm.exe on
        # Windows), no handling of stacked suffixes.
        #
        # Rewriting it correctly would recreate the actual defect — two implementations of one
        # security rule, drifting apart, where the weaker one silently wins whenever the stronger
        # one is unavailable. If the sandboxed runner cannot execute, that is not a reason to run
        # the command with less checking; it is a reason not to run it.
        logger.error("shell runner unavailable, refusing to execute unsandboxed: %s", e)
        return {
            "ok": False,
            "error": "Shell unavailable: the sandboxed runner failed to execute, and running "
                     "commands outside it is refused by design.",
            "detail": str(e)[:200],
        }

def shell_session_start(argv: list | None = None, cwd: str = "") -> dict:
    """Start a background shell process; returns session_id. Requires approval."""
    from services.infrastructure.shell_sessions import shell_session_tool

    return shell_session_tool(action="start", argv=list(argv or []), cwd=cwd or "")

def shell_session_manage(
    action: str = "poll",
    session_id: str = "",
    cwd: str = "",
    limit: int = 80,
) -> dict:
    """Poll, log, or kill a background shell session (no extra approval)."""
    from services.infrastructure.shell_sessions import shell_session_tool

    return shell_session_tool(
        action=action,
        session_id=session_id,
        cwd=cwd or "",
        limit=limit,
    )

def pip_list(cwd: str = "") -> dict:
    """List installed pip packages. cwd: optional venv path."""
    try:
        argv = [sys.executable, "-m", "pip", "list", "--format=json"]
        proc = subprocess.run(
            argv,
            cwd=cwd or str(Path.cwd()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stderr or proc.stdout or "")[:500]}
        import json as _json
        data = _json.loads(proc.stdout or "[]")
        return {"ok": True, "packages": [{"name": p["name"], "version": p["version"]} for p in data[:200]]}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def pip_install(packages: str, cwd: str = "", upgrade: bool = False) -> dict:
    """Install pip package(s). packages: space-separated names or path to requirements.txt."""
    # Always confine cwd (default process cwd included) — previously the sandbox check was skipped
    # entirely when `cwd` was empty, leaving pip running with an unconfined working directory.
    cwd_path = (Path(cwd) if cwd else Path.cwd()).resolve()
    if not inside_sandbox(cwd_path):
        return {"ok": False, "error": "cwd outside sandbox"}
    argv = [sys.executable, "-m", "pip", "install"]
    if upgrade:
        argv.append("--upgrade")
    pkg = packages.strip()
    if pkg.endswith(".txt") and Path(pkg).exists():
        argv.append("-r")
        argv.append(pkg)
    else:
        argv.extend(pkg.split())
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd_path),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        return {"ok": proc.returncode == 0, "output": (proc.stdout or proc.stderr or "")[:4000]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "pip install timed out"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def env_info() -> dict:
    """Return system info: OS, Python version, CPU, RAM, GPU, installed key packages."""
    import platform
    import sys as _sys
    info: dict = {
        "os": platform.system(),
        "os_version": platform.version(),
        "python": _sys.version.split()[0],
        "architecture": platform.machine(),
    }
    try:
        import psutil
        mem = psutil.virtual_memory()
        info["ram_total_gb"] = round(mem.total / (1024**3), 1)
        info["ram_available_gb"] = round(mem.available / (1024**3), 1)
        info["cpu_logical"] = psutil.cpu_count(logical=True)
    except Exception:
        pass
    try:
        r = subprocess.run(  # noqa: F841
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=8, encoding="utf-8", errors="replace",
        )
        if r.returncode == 0:
            info["gpu"] = r.stdout.strip()
    except Exception:
        info["gpu"] = "none / not detected"
    key_packages = ["fastapi", "uvicorn", "llama_cpp", "chromadb", "sentence_transformers",
                    "playwright", "faster_whisper", "psutil", "rank_bm25"]
    installed = {}
    import importlib.metadata as _meta
    for pkg in key_packages:
        try:
            installed[pkg] = _meta.version(pkg.replace("_", "-"))
        except Exception:
            installed[pkg] = "not installed"
    info["packages"] = installed
    return {"ok": True, **info}

def check_port(host: str, port: int, timeout: float = 3.0) -> dict:
    """Check if a TCP port is open. Returns: open/closed, response time ms."""
    import socket as _sock
    import time as _time
    start = _time.time()
    try:
        s = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
        s.settimeout(timeout)
        result = s.connect_ex((host, port))
        s.close()
        return {"ok": True, "host": host, "port": port, "open": result == 0, "response_ms": round((_time.time()-start)*1000, 1)}
    except Exception as e:
        return {"ok": False, "host": host, "port": port, "open": False, "error": str(e)}

def docker_ps(all_containers: bool = False) -> dict:
    """List Docker containers. all_containers=True includes stopped."""
    try:
        argv = ["docker", "ps", "-a"] if all_containers else ["docker", "ps"]
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        return {"ok": proc.returncode == 0, "output": (proc.stdout or proc.stderr or "")[:4000]}
    except FileNotFoundError:
        return {"ok": False, "error": "Docker not found or not in PATH"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def _docker_dangerous_flags(args: str) -> list[str]:
    """Return any sandbox-escaping docker flags present in *args*.

    Blocks host bind mounts / devices, privileged mode, added capabilities,
    relaxed security options, and host-namespace sharing — all of which let a
    container reach outside the sandbox regardless of approval.
    """
    toks = args.split()
    blocked: list[str] = []
    mount_flags = {"-v", "--volume", "--mount", "--device", "--cap-add", "--security-opt"}
    ns_flags = {"--network", "--net", "--pid", "--ipc", "--uts", "--userns"}
    for i, t in enumerate(toks):
        tl = t.lower()
        base, _, inline = tl.partition("=")
        val = inline if inline else (toks[i + 1].lower() if i + 1 < len(toks) else "")
        if base == "--privileged":
            blocked.append(t)
        elif base in mount_flags:
            blocked.append(t)
        elif base in ns_flags and "host" in val:
            blocked.append(t)
    return blocked


def docker_run(image: str, args: str = "", name: str = "", rm: bool = True) -> dict:
    """Run a Docker container. args: extra docker run args. name: container name. rm: remove when stopped."""
    if args:
        bad = _docker_dangerous_flags(args)
        if bad:
            return {
                "ok": False,
                "error": "Refused sandbox-escaping docker flags (host mount/device/namespace/privileged): " + ", ".join(bad),
            }
    argv = ["docker", "run"]
    if rm:
        argv.append("--rm")
    if name:
        argv.extend(["--name", name])
    argv.append(image)
    if args:
        argv.extend(args.split())
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return {"ok": proc.returncode == 0, "output": (proc.stdout or proc.stderr or "")[:4000]}
    except FileNotFoundError:
        return {"ok": False, "error": "Docker not found"}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def check_ci(repo: str, provider: str = "github") -> dict:
    """Recent GitHub Actions runs. repo: a local clone (its origin must be on GitHub) or an owner/repo slug.
    Private repositories need GITHUB_TOKEN in the environment."""
    if (provider or "github").strip().lower() != "github":
        return {"ok": False, "error": f"check_ci supports GitHub Actions only, not {provider!r}"}
    slug = ""
    repo_path = Path(repo)
    if repo_path.is_dir():
        r = subprocess.run(["git", "remote", "get-url", "origin"], cwd=str(repo_path), capture_output=True, text=True)
        url = (r.stdout or "").strip()
        m = re.search(r"github\.com[/:]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
        if not m:
            return {"ok": False, "error": f"{repo} has no GitHub origin remote ({url or 'no origin'})"}
        slug = f"{m.group(1)}/{m.group(2)}"
    elif re.fullmatch(r"[\w.-]+/[\w.-]+", (repo or "").strip()):
        slug = repo.strip()
    else:
        return {"ok": False, "error": f"{repo!r} is neither a local git folder nor an owner/repo slug"}
    import json as _json
    import os as _os
    import urllib.error
    import urllib.request

    headers = {"Accept": "application/vnd.github.v3+json", "User-Agent": "Layla/1.0"}
    token = _os.environ.get("GITHUB_TOKEN", "")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{slug}/actions/runs?per_page=5", headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = _json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        hint = " (private repository? set GITHUB_TOKEN)" if e.code == 404 and not token else ""
        return {"ok": False, "repo": slug, "error": f"GitHub answered HTTP {e.code}{hint}"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"ok": False, "repo": slug, "error": str(e)}
    runs = data.get("workflow_runs", [])[:5]
    return {"ok": True, "provider": "github", "repo": slug,
            "runs": [{"name": r.get("name"), "branch": r.get("head_branch"), "status": r.get("status"),
                      "conclusion": r.get("conclusion"), "created_at": r.get("created_at")} for r in runs]}

def disk_usage(path: str = ".") -> dict:
    """Disk usage for path. Returns used/total/free in GB."""
    try:
        import shutil
        p = Path(path)
        if not p.exists():
            p = Path.cwd()
        total, used, free = shutil.disk_usage(str(p))
        return {"ok": True, "path": str(p), "total_gb": round(total / (1024**3), 2), "used_gb": round(used / (1024**3), 2), "free_gb": round(free / (1024**3), 2)}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def process_list(limit: int = 20) -> dict:
    """List running processes (top by CPU/memory). Requires psutil."""
    try:
        import psutil
        procs = []
        for p in sorted(psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]), key=lambda x: (x.info.get("cpu_percent") or 0) + (x.info.get("memory_percent") or 0), reverse=True)[:limit]:
            try:
                procs.append({"pid": p.info["pid"], "name": (p.info.get("name") or "")[:40], "cpu": p.info.get("cpu_percent"), "memory": p.info.get("memory_percent")})
            except (psutil.NoSuchProcess, KeyError):
                pass
        return {"ok": True, "processes": procs}
    except ImportError:
        return {"ok": False, "error": "psutil not installed: pip install psutil"}
    except Exception as e:
        return {"ok": False, "error": str(e)}



def _measure_served_speed(cfg: dict) -> dict:
    """Tokens/sec of the model server Layla is using: one short generation, timed end to end."""
    import time as _time

    from services.llm.llm_gateway import run_completion

    t0 = _time.perf_counter()
    out = run_completion("Count from 1 to 60, separated by spaces.", max_tokens=128, temperature=0.0, stream=False)
    dt = _time.perf_counter() - t0
    choice = ((out or {}).get("choices") or [{}])[0] if isinstance(out, dict) else {}
    text = ((choice.get("message") or {}).get("content") or choice.get("text") or "") if isinstance(choice, dict) else ""
    n = ((out or {}).get("usage") or {}).get("completion_tokens") if isinstance(out, dict) else None
    if not text.strip() or text.startswith(("The model server refused", "Could not reach")):
        return {"ok": False, "error": text.strip()[:300] or "no reply from the model server"}
    n = int(n or max(1, len(text) // 4))
    return {"ok": True, "backend": "model_server", "model": cfg.get("remote_model_name") or "",
            "completion_tokens": n, "seconds": round(dt, 2), "tokens_per_sec": round(n / dt, 1) if dt > 0 else None,
            "note": "end-to-end, including prompt processing and the HTTP round trip"}


def benchmark_hardware(measure_speed: bool = False) -> dict:
    """Report this machine's capability tier and the settings Layla auto-tuned for it.

    Surfaces the hardware-adaptive profile Layla already applies automatically (no config needed):
    the detected tier, inference settings (context window, GPU offload, threads), how rich the
    per-turn pipeline is, and a plain-English summary of what runs well here. Set measure_speed=True
    to also run a short generation and report tokens/sec (needs a loaded model; slower).
    """
    try:
        from services.infrastructure.auto_tune import compute_optimization_profile
        profile = compute_optimization_profile()
    except Exception as e:
        return {"ok": False, "error": f"could not compute optimization profile: {e}"}
    tier = str(profile.get("_opt_tier") or "unknown")
    cores = ram_gb = None
    try:
        import psutil
        cores = psutil.cpu_count(logical=False)
        ram_gb = round(psutil.virtual_memory().total / (1024 ** 3), 1)
    except Exception:
        pass
    on_gpu = int(profile.get("n_gpu_layers") or 0) != 0
    _TIER_SUMMARY = {
        "potato": "Lean mode: CPU-only, low cores/RAM. Chat, code and web tools all work; replies are slower "
                  "and heavy extras (huge context, extra reasoning passes) are trimmed automatically so it stays responsive.",
        "cpu": "CPU inference: usable at a few tokens/sec. Good for chat, code and research; very large contexts feel slow.",
        "cpu_plus": "Stronger CPU: comfortable for everyday chat/code/research on the CPU; still no GPU speed-up.",
        "gpu_low": "GPU-accelerated (entry): fast replies, full pipeline, bigger context.",
        "gpu_mid": "GPU-accelerated (solid): fast, full pipeline, speculative decoding where it helps.",
        "gpu_high": "GPU-accelerated (strong): largest context and the richest pipeline; near-instant replies.",
    }
    report = {
        "ok": True,
        "tier": tier,
        "accelerator": "gpu" if on_gpu else "cpu",
        "cpu_physical_cores": cores,
        "ram_gb": ram_gb,
        "applied_settings": {
            "n_ctx": profile.get("n_ctx"),
            "n_gpu_layers": profile.get("n_gpu_layers"),
            "n_threads": profile.get("n_threads"),
            "n_batch": profile.get("n_batch"),
            "flash_attn": profile.get("flash_attn"),
        },
        "pipeline": {
            k: profile.get(k) for k in
            ("hyde_enabled", "self_reflection_enabled", "multi_agent_enabled", "reasoning_depth",
             "system_head_budget_ratio")
            if k in profile
        },
        "summary": _TIER_SUMMARY.get(tier, "A hardware-appropriate profile is applied automatically."),
        "note": "These settings are applied automatically on every start (auto_tune) — no hand-tuning needed.",
    }
    if measure_speed:
        try:
            import runtime_safety
            from services.llm.inference_router import inference_backend_uses_local_gguf

            cfg = runtime_safety.load_config()
            if not inference_backend_uses_local_gguf(cfg):
                # Time the engine that actually answers. Loading the local GGUF to "measure" it put a second
                # model in Layla's process beside the model server (live: +8 GB RAM, every request refused).
                report["speed"] = _measure_served_speed(cfg)
            else:
                from services.llm.model_manager import benchmark_model
                mdl = str(cfg.get("model_filename") or "")
                report["speed"] = benchmark_model(mdl) if mdl else {"ok": False, "error": "no model configured"}
        except Exception as e:
            report["speed"] = {"ok": False, "error": f"speed benchmark failed: {e}"}
    return report
