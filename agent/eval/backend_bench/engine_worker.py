"""Tier A: raw engine numbers through Layla's real inference path (inference_router.run_completion).

Runs in its own process with LAYLA_DATA_DIR pointing at a per-cell config, so every cell is a cold start and
no VRAM carries over. Prints one line: RESULT {json}.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

AGENT = Path(os.environ.get("BENCH_AGENT_DIR") or Path(__file__).resolve().parents[2])

LONG_CONTEXT = (Path(__file__).parent / "long_context.txt").read_text(encoding="utf-8")
PROMPTS = {
    "chat": ("In three sentences, explain why a CNC spindle needs warm-up before heavy cuts.", 160),
    "code": ("Write a Python function that parses a G-code line like 'G1 X10.5 Y-3 F1200' into a dict of floats. "
             "Only the code.", 260),
    "prefill": (LONG_CONTEXT + "\n\nIn one word: what metal is the bracket made of?", 8),
}


class Sampler(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        import psutil
        self.psutil = psutil
        self.stop_evt = threading.Event()
        self.vram_peak = 0
        self.ram_peak = 0

    @staticmethod
    def vram() -> int:
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=5).stdout
            return int(out.strip().splitlines()[0])
        except Exception:
            return -1

    def run(self) -> None:
        while not self.stop_evt.is_set():
            self.vram_peak = max(self.vram_peak, self.vram())
            self.ram_peak = max(self.ram_peak, int(self.psutil.virtual_memory().used / 2**20))
            time.sleep(0.5)


def _text(chunk) -> str:
    if isinstance(chunk, str):
        return chunk
    if isinstance(chunk, dict):
        ch = (chunk.get("choices") or [{}])[0]
        return (ch.get("delta") or {}).get("content") or ch.get("text") or (ch.get("message") or {}).get("content") or ""
    return str(chunk)


def timed_stream(run_completion, prompt: str, max_tokens: int, timeout: int) -> dict:
    t0 = time.perf_counter()
    first = None
    last = t0
    n = 0
    text = []
    out = run_completion(prompt, max_tokens=max_tokens, temperature=0.2, stream=True, timeout_seconds=timeout)
    if isinstance(out, dict):  # a backend that ignored stream=True
        s = _text(out)
        first = last = time.perf_counter()
        return {"ttft_s": first - t0, "total_s": first - t0, "chunks": 1, "gen_tps": None, "chars": len(s),
                "text": s[:240], "streamed": False}
    for chunk in out:
        s = _text(chunk)
        if not s:
            continue
        now = time.perf_counter()
        if first is None:
            first = now
        last = now
        n += 1
        text.append(s)
    full = "".join(text)
    # Engines put 1..N tokens in a chunk, so chunks/s undercounts batching engines. Count the produced text with
    # one shared tokenizer instead (o200k): same yardstick for every backend; tokens after the first chunk.
    toks_after_first = max(0, _ntok(full) - _ntok(text[0])) if text else 0
    gen_tps = toks_after_first / (last - first) if first is not None and last > first and toks_after_first else None
    return {"ttft_s": (first - t0) if first else None, "total_s": last - t0, "chunks": n, "tokens": _ntok(full),
            "gen_tps": gen_tps, "chunk_rate": (n - 1) / (last - first) if first and last > first else None,
            "chars": len(full), "text": full[:240], "streamed": True}


_ENC = None


def _ntok(s: str) -> int:
    global _ENC
    if _ENC is None:
        import tiktoken
        _ENC = tiktoken.get_encoding("o200k_base")
    return len(_ENC.encode(s or ""))


def main() -> None:
    sys.path.insert(0, str(AGENT))
    os.chdir(AGENT)
    cell = os.environ["BENCH_CELL"]
    want_backend = os.environ["BENCH_EXPECT_BACKEND"]
    res: dict = {"cell": cell, "tier": "A", "round": int(os.environ.get("BENCH_ROUND", "0"))}
    sampler = Sampler()
    res["vram_base_mib"] = sampler.vram()
    res["ram_base_mib"] = int(sampler.psutil.virtual_memory().used / 2**20)
    sampler.start()
    t_start = time.perf_counter()
    try:
        import runtime_safety
        expect_cfg = Path(os.environ["LAYLA_DATA_DIR"]) / "runtime_config.json"
        assert Path(runtime_safety.CONFIG_FILE).resolve() == expect_cfg.resolve(), \
            f"PROBE BROKEN: config resolved to {runtime_safety.CONFIG_FILE}, expected {expect_cfg}"
        cfg = runtime_safety.load_config()
        from services.llm import inference_router
        backend = inference_router.effective_inference_backend(cfg)
        res["resolved_backend"] = backend
        res["resolved_model"] = cfg.get("model_filename") if backend == "llama_cpp" else cfg.get("remote_model_name")
        assert backend == want_backend, f"PROBE BROKEN: backend resolved to {backend}, expected {want_backend}"
        if cfg.get("model_server_enabled"):
            from services.llm import model_server
            st = model_server.start(cfg, wait=True)
            res["engine_status"] = st.get("status") if isinstance(st, dict) else str(st)
            ok = model_server.wait_until_ready(cfg, timeout=600)
            assert ok, f"engine never ready: {model_server.status(cfg)}"
            cfg = runtime_safety.load_config()
        res["engine_ready_s"] = round(time.perf_counter() - t_start, 2)
        from services.llm import llm_gateway
        rc = llm_gateway.run_completion  # the entry point the product uses (30 callers)
        res["litellm_gateway_branch"] = bool(cfg.get("litellm_enabled") and cfg.get("litellm_default_model"))
        cold = timed_stream(rc, "Say OK.", 8, 900)
        res["cold_first_reply_s"] = round(time.perf_counter() - t_start, 2)
        res["cold_text"] = cold["text"]
        res["prompts"] = {}
        for name, (prompt, mt) in PROMPTS.items():
            r = timed_stream(rc, prompt, mt, 600)
            if name == "prefill":
                r["prompt_chars"] = len(prompt)
                r["prefill_chars_per_s"] = round(len(prompt) / r["ttft_s"], 1) if r["ttft_s"] else None
                r["prompt_tokens"] = _ntok(prompt)
                r["prefill_tps"] = round(r["prompt_tokens"] / r["ttft_s"], 1) if r["ttft_s"] else None
            res["prompts"][name] = r
        res["ok"] = all(p.get("chars", 0) > 0 for p in res["prompts"].values())
    except Exception as e:  # report, never hide: a failing cell is a result
        res["ok"] = False
        res["error"] = f"{type(e).__name__}: {e}"[:600]
    finally:
        sampler.stop_evt.set()
        sampler.join(timeout=3)
        res["vram_peak_mib"] = sampler.vram_peak
        res["ram_peak_mib"] = sampler.ram_peak
        res["wall_s"] = round(time.perf_counter() - t_start, 2)
        try:
            from services.llm import model_server
            model_server.stop()
        except Exception:
            pass
        print("RESULT " + json.dumps(res), flush=True)
        os._exit(0)


if __name__ == "__main__":
    main()
