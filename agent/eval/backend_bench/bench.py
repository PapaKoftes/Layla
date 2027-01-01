"""Layla backend benchmark orchestrator.

Tier A (engine): cold start, TTFT, generation speed, prefill, VRAM/RAM, through inference_router.run_completion.
Tier B (product): a real Layla server per cell (scripts/run_real_eval helpers) running the capability golden set +
the bench tool battery, scored on the tools that actually ran (state.steps).

Rounds are interleaved (round r runs every cell, start cell rotated) per AGENTS.md §7. Every result line is
appended to $LAYLA_BENCH_DIR/results/raw.jsonl; summarize.py builds the report. Run with the main Layla .venv python.

    python bench.py --tier A --rounds 3
    python bench.py --tier B --rounds 3 --cells basalt-qwen4,llamacpp-q7

Paths and the checkout under test come from environment variables: see README.md in this folder.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()


def _p(env: str, default: Path) -> Path:
    v = os.environ.get(env)
    return Path(v).expanduser().resolve() if v else default


# Every machine-specific path comes from an environment variable (README.md lists them). A cell whose files are
# missing is skipped, not failed.
SCRIPTS = Path(__file__).resolve().parent
ROOT = _p("LAYLA_BENCH_DIR", HOME / "layla-bench")          # results, logs, per-run data dirs
AGENT = _p("LAYLA_BENCH_REPO", SCRIPTS.parents[2]) / "agent"  # the checkout to measure (default: this one)
RAW_NAME = os.environ.get("LAYLA_BENCH_RAW") or "raw.jsonl"
RESULTS = ROOT / "results"
RUNS = ROOT / "data" / "runs"
PY_MAIN = _p("LAYLA_BENCH_PY", Path(sys.executable))
PY_AIR = _p("LAYLA_BENCH_AIRLLM_PY", ROOT / "venv-airllm" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
MAIN_SITE = _p("LAYLA_BENCH_SITE", Path(__import__("sysconfig").get_paths()["purelib"]))
OLLAMA_EXE = _p("LAYLA_BENCH_OLLAMA", Path(shutil.which("ollama") or "ollama"))
OLLAMA_MODELS = os.environ.get("OLLAMA_MODELS", "")
OLLAMA_URL = "http://127.0.0.1:11434"

Q7 = _p("LAYLA_BENCH_Q7", HOME / ".layla/models/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf")
JINX = _p("LAYLA_BENCH_JINX", HOME / ".layla/models/jinx-20b.gguf")
QWEN4_GGUF = _p("LAYLA_BENCH_QWEN4_GGUF", HOME / ".layla/models/qwen4/Qwen4-35B-A3B-Q4_K_M-00001-of-00003.gguf")
QWEN4_BASALT = _p("LAYLA_BENCH_QWEN4_BASALT", HOME / ".layla/models/basalt/Qwen4-35B-A3B-NVFP4.basalt")
BASALT_DIR = _p("LAYLA_BENCH_BASALT_DIR", HOME / ".layla/basalt/app/basalt-v0.7.3-windows-x64")
LLAMA_SERVER_DIR = _p("LAYLA_BENCH_LLAMA_SERVER_DIR", HOME / ".layla/llama-b13132")
Q7_HF = _p("LAYLA_BENCH_Q7_HF", ROOT / "hf-models" / "Qwen2.5-Coder-7B-Instruct")

sys.path.insert(0, str(AGENT))
sys.path.insert(0, str(AGENT / "scripts"))
sys.path.insert(0, str(SCRIPTS))


def _ms(engine: str, model: Path, port: int, ctx: int, alias: str, kv: str = "int8") -> dict:
    d = {"model_server_enabled": True, "model_server_engine": engine, "model_server_model": str(model),
         "model_server_dir": str(BASALT_DIR if engine == "basalt" else LLAMA_SERVER_DIR),
         "model_server_port": port, "model_server_context": ctx, "model_server_alias": alias,
         "model_server_start_timeout_seconds": 600}
    if engine == "basalt":
        d["model_server_kv"] = kv
    return d


# kind: engine worker to use. expect: what inference_router must resolve to (probe precondition).
# ext_engine: an engine the orchestrator starts itself (Layla does not manage it). needs: files that must exist.
CELLS: dict[str, dict] = {
    "llamacpp-q7": {"expect": "llama_cpp", "needs": [Q7], "model": "Qwen2.5-Coder-7B Q4_K_M",
                    "cfg": {"inference_backend": "llama_cpp", "model_filename": Q7.name, "models_dir": str(Q7.parent)}},
    "llamacpp-jinx": {"expect": "llama_cpp", "needs": [JINX], "model": "jinx-20b (gpt-oss) GGUF",
                      "cfg": {"inference_backend": "llama_cpp", "model_filename": JINX.name, "models_dir": str(JINX.parent)}},
    "llamaserver-q7": {"expect": "openai_compatible", "needs": [Q7], "model": "Qwen2.5-Coder-7B Q4_K_M",
                       "cfg": _ms("llama_server", Q7, 8091, 8192, "layla")},
    "llamaserver-jinx": {"expect": "openai_compatible", "needs": [JINX], "model": "jinx-20b (gpt-oss) GGUF",
                         "cfg": _ms("llama_server", JINX, 8091, 8192, "layla")},
    "llamaserver-qwen4": {"expect": "openai_compatible", "needs": [QWEN4_GGUF], "model": "Qwen4-35B-A3B Q4_K_M",
                          "cfg": _ms("llama_server", QWEN4_GGUF, 8091, 8192, "layla")},
    "basalt-qwen4": {"expect": "openai_compatible", "needs": [QWEN4_BASALT], "model": "Qwen4-35B-A3B NVFP4 (production)",
                     "cfg": _ms("basalt", QWEN4_BASALT, 8090, 32768, "qwen4")},
    "ollama-q7": {"expect": "ollama", "needs": [Q7], "ollama_model": "bench-q7", "ollama_from": Q7,
                  "model": "Qwen2.5-Coder-7B Q4_K_M",
                  "cfg": {"inference_backend": "ollama", "ollama_base_url": OLLAMA_URL, "remote_model_name": "bench-q7"}},
    "ollama-jinx": {"expect": "ollama", "needs": [JINX], "ollama_model": "bench-jinx", "ollama_from": JINX,
                    "model": "jinx-20b (gpt-oss) GGUF",
                    "cfg": {"inference_backend": "ollama", "ollama_base_url": OLLAMA_URL, "remote_model_name": "bench-jinx"}},
    "ollama-qwen4": {"expect": "ollama", "needs": [QWEN4_GGUF], "ollama_model": "bench-qwen4", "ollama_from": QWEN4_GGUF,
                     "model": "Qwen4-35B-A3B Q4_K_M",
                     "cfg": {"inference_backend": "ollama", "ollama_base_url": OLLAMA_URL, "remote_model_name": "bench-qwen4"}},
    # As a user would configure it: litellm on, default model set. remote_model_name left alone.
    "litellm-basalt-asconfigured": {"expect": "litellm", "needs": [QWEN4_BASALT], "ext_engine": "basalt",
                                    "model": "Qwen4 NVFP4 via LiteLLM", "env": {"OPENAI_API_BASE": "http://127.0.0.1:8090/v1",
                                                                              "OPENAI_API_KEY": "sk-local-bench"},
                                    "cfg": {"inference_backend": "litellm", "litellm_enabled": True,
                                            "litellm_default_model": "openai/qwen4"}},
    # inference_backend=litellm alone (no litellm_enabled switch): llm_gateway skips its branch, so the
    # inference_router litellm branch runs, which passes remote_model_name instead of litellm_default_model.
    "litellm-backend-only": {"expect": "litellm", "needs": [QWEN4_BASALT], "ext_engine": "basalt",
                             "model": "Qwen4 NVFP4 via LiteLLM", "env": {"OPENAI_API_BASE": "http://127.0.0.1:8090/v1",
                                                                       "OPENAI_API_KEY": "sk-local-bench"},
                             "cfg": {"inference_backend": "litellm", "litellm_default_model": "openai/qwen4"}},
    # Same backends with a GGUF on disk: /agent's readiness check (model_loaded_status) only counts
    # llama_server_url as remote, so Ollama/LiteLLM-only setups are refused with 503 no_model. A present
    # GGUF gets past the check (it is not loaded) so the model itself can be scored.
    "ollama-q7-gguf": {"expect": "ollama", "needs": [Q7], "ollama_model": "bench-q7", "ollama_from": Q7,
                       "model": "Qwen2.5-Coder-7B Q4_K_M",
                       "cfg": {"inference_backend": "ollama", "ollama_base_url": OLLAMA_URL,
                               "remote_model_name": "bench-q7", "model_filename": Q7.name, "models_dir": str(Q7.parent)}},
    "litellm-basalt-gguf": {"expect": "litellm", "needs": [QWEN4_BASALT, Q7], "ext_engine": "basalt",
                            "model": "Qwen4 NVFP4 via LiteLLM", "env": {"OPENAI_API_BASE": "http://127.0.0.1:8090/v1",
                                                                      "OPENAI_API_KEY": "sk-local-bench"},
                            "cfg": {"inference_backend": "litellm", "litellm_enabled": True,
                                    "litellm_default_model": "openai/qwen4", "model_filename": Q7.name,
                                    "models_dir": str(Q7.parent)}},
    # LiteLLM -> Ollama's OpenAI endpoint, no GGUF, inference_backend only, server given by litellm_api_base.
    # Before the 1.7.8 fixes this was refused 503 no_model and would have sent "llama3.1" as the model.
    "litellm-ollama-q7": {"expect": "litellm", "needs": [Q7], "ollama_model": "bench-q7", "ollama_from": Q7,
                          "model": "Qwen2.5-Coder-7B via LiteLLM->Ollama", "env": {"OPENAI_API_KEY": "sk-local-bench"},
                          "cfg": {"inference_backend": "litellm", "litellm_default_model": "openai/bench-q7",
                                  "litellm_api_base": OLLAMA_URL + "/v1"}},
    "airllm-q7": {"expect": "airllm", "needs": [Q7_HF / "config.json", PY_AIR], "worker": "airllm", "tier_b": False,
                  "model": "Qwen2.5-Coder-7B fp16 (HF)",
                  "cfg": {"airllm_enabled": True, "airllm_model_path": str(Q7_HF),
                          "airllm_cache_dir": str(ROOT / "airllm-cache"), "airllm_device": "cuda"}},
}


def base_cfg(sandbox: Path) -> dict:
    from run_real_eval import build_isolated_config
    c = build_isolated_config("unused.gguf", str(ROOT), str(sandbox))
    c.update({"n_gpu_layers": -1, "n_ctx": 8192, "max_tool_calls": 5, "max_runtime_seconds": 240,
              "temperature": 0.2, "response_cache_enabled": False, "completion_cache_enabled": False,
              "llm_timeout_seconds": 600})
    return c


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    (ROOT / "logs").mkdir(parents=True, exist_ok=True)
    with open(ROOT / "logs" / "bench.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def record(row: dict) -> None:
    row["ts"] = datetime.now(timezone.utc).isoformat()
    RESULTS.mkdir(parents=True, exist_ok=True)
    row.setdefault("code", str(AGENT.parent))
    with open(RESULTS / RAW_NAME, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def vram_used() -> int:
    from engine_worker import Sampler
    return Sampler.vram()


def wait_gpu_idle(limit_mib: int, timeout: float = 120) -> int:
    t0 = time.time()
    v = vram_used()
    while v > limit_mib and time.time() - t0 < timeout:
        time.sleep(3)
        v = vram_used()
    return v


def http_ok(url: str, timeout: float = 3) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


# ── Ollama lifecycle (models on D, imported from the GGUFs already on disk) ──

_ollama_proc: subprocess.Popen | None = None


def ollama_up() -> None:
    global _ollama_proc
    if http_ok(OLLAMA_URL + "/api/version"):
        return
    env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11434", OLLAMA_NOPRUNE="1")
    if OLLAMA_MODELS:
        env["OLLAMA_MODELS"] = OLLAMA_MODELS
    _ollama_proc = subprocess.Popen([str(OLLAMA_EXE), "serve"], env=env,
                                    stdout=open(ROOT / "logs" / "ollama-serve.log", "a"), stderr=subprocess.STDOUT)
    for _ in range(60):
        if http_ok(OLLAMA_URL + "/api/version"):
            return
        time.sleep(1)
    raise RuntimeError("ollama serve never answered")


def ollama_ensure_model(name: str, gguf: Path) -> str:
    with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=10) as r:
        have = {m["name"].split(":")[0] for m in json.loads(r.read())["models"]}
    if name in have:
        return "present"
    mf = ROOT / "data" / f"Modelfile.{name}"
    mf.write_text(f"FROM {gguf.as_posix()}\nPARAMETER num_ctx 8192\n", encoding="utf-8")
    t0 = time.time()
    p = subprocess.run([str(OLLAMA_EXE), "create", name, "-f", str(mf)], capture_output=True, text=True,
                       env=dict(os.environ, OLLAMA_HOST="127.0.0.1:11434"), timeout=3600)
    if p.returncode != 0:
        raise RuntimeError(f"ollama create {name} failed: {(p.stderr or p.stdout)[-400:]}")
    return f"imported in {time.time()-t0:.0f}s"


def ollama_unload(name: str) -> None:
    try:
        req = urllib.request.Request(OLLAMA_URL + "/api/generate", data=json.dumps(
            {"model": name, "keep_alive": 0}).encode(), headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=60).read()
    except Exception:
        pass


def ollama_down() -> None:
    if _ollama_proc and _ollama_proc.poll() is None:
        _ollama_proc.terminate()
        try:
            _ollama_proc.wait(20)
        except Exception:
            _ollama_proc.kill()


# ── External engine (for LiteLLM cells) ──

def ext_engine_start(cell: dict) -> subprocess.Popen:
    os.environ["LAYLA_DATA_DIR"] = str(ROOT / "data" / "ext-engine")
    from services.llm import model_server
    cfg = _ms("basalt", QWEN4_BASALT, 8090, 32768, "qwen4")
    argv, env, cwd = model_server.build_command(cfg)
    proc = subprocess.Popen(argv, env=env, cwd=str(cwd), stdout=open(ROOT / "logs" / "ext-basalt.log", "a"),
                            stderr=subprocess.STDOUT)
    for _ in range(600):
        if http_ok("http://127.0.0.1:8090/health"):
            return proc
        if proc.poll() is not None:
            raise RuntimeError("external basalt exited during start")
        time.sleep(1)
    proc.kill()
    raise RuntimeError("external basalt never became healthy")


def ext_engine_stop(proc: subprocess.Popen | None) -> None:
    if proc and proc.poll() is None:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)


# ── Cell setup ──

def make_data_dir(cell_id: str, tier: str, rnd: int) -> tuple[Path, dict]:
    from fixture import build
    d = RUNS / f"{tier}-r{rnd}-{cell_id}"
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    sandbox = build(d / "sandbox")
    cfg = base_cfg(sandbox)
    cfg.update(CELLS[cell_id]["cfg"])
    d.mkdir(parents=True, exist_ok=True)
    (d / "runtime_config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return d, cfg


def precheck(cell_id: str) -> str | None:
    missing = [str(p) for p in CELLS[cell_id].get("needs", []) if not Path(p).exists()]
    if missing:
        return "missing: " + ", ".join(missing)
    if cell_id.startswith("ollama") and not OLLAMA_EXE.exists():
        return "ollama not installed"
    return None


def prepare(cell_id: str) -> tuple[subprocess.Popen | None, dict]:
    cell = CELLS[cell_id]
    info: dict = {}
    proc = None
    if "ollama_model" in cell:
        ollama_up()
        info["ollama_import"] = ollama_ensure_model(cell["ollama_model"], cell["ollama_from"])
    if cell.get("ext_engine"):
        t0 = time.time()
        proc = ext_engine_start(cell)
        info["ext_engine_ready_s"] = round(time.time() - t0, 1)
    return proc, info


def teardown(cell_id: str, proc) -> None:
    cell = CELLS[cell_id]
    if "ollama_model" in cell:
        ollama_unload(cell["ollama_model"])
    ext_engine_stop(proc)


# ── Tier A ──

def run_tier_a(cell_id: str, rnd: int, base_vram: int) -> None:
    cell = CELLS[cell_id]
    skip = precheck(cell_id)
    if skip:
        record({"cell": cell_id, "tier": "A", "round": rnd, "ok": False, "skipped": skip})
        log(f"A r{rnd} {cell_id}: SKIP {skip}")
        return
    v = wait_gpu_idle(base_vram + 600)
    proc, info = None, {}
    try:
        proc, info = prepare(cell_id)
        d, _ = make_data_dir(cell_id, "A", rnd)
        env = dict(os.environ, LAYLA_DATA_DIR=str(d), BENCH_CELL=cell_id, BENCH_ROUND=str(rnd),
                   BENCH_AGENT_DIR=str(AGENT), BENCH_EXPECT_BACKEND=cell["expect"], PYTHONIOENCODING="utf-8",
                   HF_HUB_OFFLINE="1", **cell.get("env", {}))
        if cell.get("worker") == "airllm":
            argv = [str(PY_AIR), "-I", str(SCRIPTS / "airllm_worker.py")]
            env["BENCH_MAIN_SITE"] = str(MAIN_SITE)
            env["PYTHONPATH"] = str(SCRIPTS)
        else:
            argv = [str(PY_MAIN), str(SCRIPTS / "engine_worker.py")]
        t0 = time.time()
        p = subprocess.run(argv, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=3600)
        line = next((ln for ln in p.stdout.splitlines() if ln.startswith("RESULT ")), None)
        row = json.loads(line[7:]) if line else {"cell": cell_id, "tier": "A", "round": rnd, "ok": False,
                                                 "error": "worker printed no RESULT",
                                                 "stderr_tail": (p.stderr or "")[-1500:]}
        if not row.get("ok"):
            row["stderr_tail"] = (p.stderr or "")[-1500:]
        row.update({"model": cell["model"], "gpu_before_mib": v, "prep": info, "worker_s": round(time.time() - t0, 1)})
        record(row)
        pr = row.get("prompts", {})
        tps = pr.get("code", {}).get("gen_tps")
        log(f"A r{rnd} {cell_id}: ok={row.get('ok')} cold={row.get('cold_first_reply_s')}s "
            f"gen={tps and round(tps, 1)}/s err={row.get('error', '')[:120]}")
    except Exception as e:
        record({"cell": cell_id, "tier": "A", "round": rnd, "ok": False, "error": f"{type(e).__name__}: {e}"[:600],
                "model": cell["model"]})
        log(f"A r{rnd} {cell_id}: ERROR {e}")
    finally:
        teardown(cell_id, proc)


# ── Tier B ──

def run_tier_b(cell_id: str, rnd: int, base_vram: int, case_files: list[Path], case_timeout: int) -> None:
    cell = CELLS[cell_id]
    if cell.get("tier_b") is False:
        record({"cell": cell_id, "tier": "B", "round": rnd, "ok": False,
                "skipped": "not reachable from the agent loop (no inference_router backend)"})
        return
    skip = precheck(cell_id)
    if skip:
        record({"cell": cell_id, "tier": "B", "round": rnd, "ok": False, "skipped": skip})
        log(f"B r{rnd} {cell_id}: SKIP {skip}")
        return
    from run_real_eval import _free_port, load_run_golden, start_server, stop_server, wait_for_health
    wait_gpu_idle(base_vram + 600)
    proc, info = None, {}
    srv = None
    try:
        proc, info = prepare(cell_id)
        d, _ = make_data_dir(cell_id, "B", rnd)
        port = _free_port()
        url = f"http://127.0.0.1:{port}"
        for k, v in cell.get("env", {}).items():
            os.environ[k] = v
        t0 = time.time()
        srv = start_server(str(PY_MAIN), port, d, d / "server.log")
        healthy = wait_for_health(url, 900, srv)
        boot_s = round(time.time() - t0, 1)
        if not healthy:
            tail = (d / "server.log").read_text(encoding="utf-8", errors="replace")[-1500:]
            record({"cell": cell_id, "tier": "B", "round": rnd, "ok": False, "error": "server never healthy",
                    "log_tail": tail, "model": cell["model"]})
            log(f"B r{rnd} {cell_id}: server never healthy")
            return
        rg = load_run_golden()
        try:
            rg._complete(url, "layla", "Say OK.", timeout=600)
        except Exception:
            pass
        warm_s = round(time.time() - t0, 1)
        agg = {"passed": 0, "total": 0, "per_kind": {}, "rows": []}
        for cf in case_files:
            r = rg.run(url, "layla", 0, case_timeout, f"bench-{cell_id}", cases_path=str(cf))
            agg["passed"] += r["passed"]
            agg["total"] += r["total"]
            for k, v in r["per_kind"].items():
                a = agg["per_kind"].setdefault(k, {"passed": 0, "total": 0})
                a["passed"] += v["passed"]
                a["total"] += v["total"]
            for row in r["rows"]:
                row["file"] = cf.name
            agg["rows"].extend(r["rows"])
        agg.update({"cell": cell_id, "tier": "B", "round": rnd, "ok": True, "model": cell["model"],
                    "boot_s": boot_s, "warm_s": warm_s, "prep": info,
                    "rate": round(100 * agg["passed"] / agg["total"], 1) if agg["total"] else 0.0,
                    "case_seconds": [r["seconds"] for r in agg["rows"]]})
        record(agg)
        log(f"B r{rnd} {cell_id}: {agg['passed']}/{agg['total']} per_kind={agg['per_kind']}")
    except Exception as e:
        record({"cell": cell_id, "tier": "B", "round": rnd, "ok": False, "error": f"{type(e).__name__}: {e}"[:600],
                "model": cell["model"]})
        log(f"B r{rnd} {cell_id}: ERROR {e}")
    finally:
        if srv is not None:
            stop_server(srv)
        for k in cell.get("env", {}):
            os.environ.pop(k, None)
        teardown(cell_id, proc)
        subprocess.run(["taskkill", "/IM", "basalt.exe", "/F"], capture_output=True)
        subprocess.run(["taskkill", "/IM", "llama-server.exe", "/F"], capture_output=True)


def _take_run_lock() -> None:
    """One benchmark at a time: two runs on one GPU measure each other."""
    import psutil

    lock = ROOT / "bench.lock"
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            import atexit
            atexit.register(lambda: lock.unlink(missing_ok=True))
            return
        except FileExistsError:
            try:
                pid = int(lock.read_text().strip() or 0)
            except Exception:
                pid = 0
            if not pid or not psutil.pid_exists(pid):
                lock.unlink(missing_ok=True)
                continue
            log(f"waiting for benchmark pid {pid} to finish")
            time.sleep(30)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", choices=["A", "B"], required=True)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--cells", default="")
    ap.add_argument("--case-timeout", type=int, default=240)
    ap.add_argument("--start-round", type=int, default=1)
    ap.add_argument("--cases", default="", help="comma-separated case ids: run only these (a quick probe)")
    a = ap.parse_args()
    _take_run_lock()
    cells = [c.strip() for c in a.cells.split(",") if c.strip()] or list(CELLS)
    unknown = [c for c in cells if c not in CELLS]
    assert not unknown, f"unknown cells: {unknown}"
    base_vram = vram_used()
    log(f"=== tier {a.tier} rounds={a.rounds} cells={cells} base_vram={base_vram}MiB ===")
    case_files = [AGENT / "eval" / "golden_capabilities.json", SCRIPTS / "bench_tool_cases.json"]
    if a.cases:
        want = {c.strip() for c in a.cases.split(",") if c.strip()}
        picked = []
        for cf in case_files:
            d = json.loads(cf.read_text(encoding="utf-8"))
            d["cases"] = [c for c in d["cases"] if c["id"] in want]
            if d["cases"]:
                out = ROOT / "logs" / f"cases-{cf.stem}.json"
                out.write_text(json.dumps(d), encoding="utf-8")
                picked.append(out)
        found = {c["id"] for f in picked for c in json.loads(f.read_text(encoding="utf-8"))["cases"]}
        assert found == want, f"unknown case ids: {sorted(want - found)}"
        case_files = picked
    try:
        for rnd in range(a.start_round, a.rounds + 1):
            k = (rnd - 1) % len(cells)
            order = cells[k:] + cells[:k]
            for c in order:
                if a.tier == "A":
                    run_tier_a(c, rnd, base_vram)
                else:
                    run_tier_b(c, rnd, base_vram, case_files, a.case_timeout)
    finally:
        ollama_down()
    log("=== done ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
