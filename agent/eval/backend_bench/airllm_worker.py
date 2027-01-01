"""Tier A for AirLLM, run inside venv-airllm. AirLLM is not an inference_router backend, so the 'real path' is
Layla's services/llm/airllm_runner.generate (what /intelligence/airllm/generate calls). Prints RESULT {json}."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

AGENT = Path(os.environ["BENCH_AGENT_DIR"])
MAIN_SITE = os.environ.get("BENCH_MAIN_SITE", "")
sys.path.insert(0, str(AGENT))
if MAIN_SITE:
    sys.path.append(MAIN_SITE)  # Layla's own deps, AFTER this venv's torch/transformers
os.chdir(AGENT)
sys.path.insert(0, str(Path(__file__).parent))
from engine_worker import PROMPTS, Sampler  # noqa: E402


def main() -> None:
    res: dict = {"cell": os.environ["BENCH_CELL"], "tier": "A", "round": int(os.environ.get("BENCH_ROUND", "0")),
                 "resolved_backend": "airllm (side endpoint, not an inference_router backend)"}
    s = Sampler()
    res["vram_base_mib"] = s.vram()
    res["ram_base_mib"] = int(s.psutil.virtual_memory().used / 2**20)
    s.start()
    t0 = time.perf_counter()
    try:
        import runtime_safety
        expect = Path(os.environ["LAYLA_DATA_DIR"]) / "runtime_config.json"
        assert Path(runtime_safety.CONFIG_FILE).resolve() == expect.resolve(), "PROBE BROKEN: wrong config"
        from services.llm import airllm_runner as ar
        res["info"] = ar.get_info()
        res["prompts"] = {}
        for name, (prompt, mt) in PROMPTS.items():
            mt = min(mt, 24)  # layer streaming: every token re-reads the whole model from disk
            p0 = time.perf_counter()
            out = ar.generate(prompt, max_tokens=mt, temperature=0.2)
            dt = time.perf_counter() - p0
            text = out.get("text") or ""
            ntok = out.get("tokens_generated") or 0
            gen_s = (out.get("duration_ms") or 0) / 1000
            res["prompts"][name] = {"total_s": round(dt, 2), "chars": len(text), "text": text[:240],
                                    "error": out.get("error"), "tokens": ntok,
                                    "gen_tps": round(ntok / gen_s, 3) if ntok and gen_s else None}
            if "cold_first_reply_s" not in res:
                res["cold_first_reply_s"] = round(time.perf_counter() - t0, 2)
        res["ok"] = all(p["chars"] > 0 and not p["error"] for p in res["prompts"].values())
    except Exception as e:
        res["ok"] = False
        res["error"] = f"{type(e).__name__}: {e}"[:600]
        res["trace"] = traceback.format_exc()[-1200:]
    finally:
        s.stop_evt.set()
        s.join(timeout=3)
        res["vram_peak_mib"], res["ram_peak_mib"] = s.vram_peak, s.ram_peak
        res["wall_s"] = round(time.perf_counter() - t0, 2)
        print("RESULT " + json.dumps(res), flush=True)
        os._exit(0)


if __name__ == "__main__":
    main()
