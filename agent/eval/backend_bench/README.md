# Backend benchmark harness

Measures every inference backend Layla can use: speed through Layla's own inference path (Tier A) and whether the
agent gets real work done with it (Tier B). The results and their reading are in
[docs/BACKEND_BENCHMARK_2026-12.md](../../../docs/BACKEND_BENCHMARK_2026-12.md).

Nothing here is run by the test suite. It drives real models on a GPU, takes minutes to hours, and needs the
model files listed below.

## What is measured

| Tier | Runs | Measures | Scored on |
|---|---|---|---|
| **A: engine** | `engine_worker.py` in a fresh process per cell, calling `llm_gateway.run_completion` (the entry point the product uses) | cold start to first reply, time to first token, generation tok/s, prefill tok/s on a ~4k-token prompt, peak VRAM and RAM | tiktoken `o200k` token counts of the output text, the same for every engine |
| **B: product** | a real Layla server per cell (`agent/scripts/run_real_eval.py` helpers) on an isolated data dir | `agent/eval/golden_capabilities.json` (9 cases) + `bench_tool_cases.json` (8 cases) | tool cases pass only if the expected tool actually ran (`state.steps`) and the answer holds a value that is only in the fixture files (`fixture.py`) |

## Rules that keep the numbers honest

- **Interleaved rounds.** Round *r* runs every cell, starting one cell later each round, so drift on a warming
  laptop spreads over all cells. Report the mean with the min-max spread.
- **No caches.** `response_cache_enabled` and `completion_cache_enabled` are off in every cell. A cached replay
  is not a sample.
- **Probes check themselves.** The worker asserts the config file it loaded and the backend the router resolved.
  A cell that silently ran on the wrong backend is an error, not a result.
- **One run at a time.** `bench.lock` in `$LAYLA_BENCH_DIR` makes a second run wait: two runs on one GPU
  measure each other.
- **Missing files skip.** A cell whose model or engine isn't installed is recorded as skipped.

## Running

Use the Python environment Layla runs in.

```powershell
python agent/eval/backend_bench/bench.py --tier A --rounds 3
python agent/eval/backend_bench/bench.py --tier B --rounds 3 --cells basalt-qwen4,llamaserver-q7
python agent/eval/backend_bench/summarize.py            # results/REPORT.md + summary.csv
python agent/eval/backend_bench/summarize.py after.jsonl # a second result file -> REPORT-after.md
```

`--cells` takes the names in `CELLS` in `bench.py`; `--start-round` resumes an interrupted run; `--cases
b-grep-config,tool-memory-search` runs only those case ids (a quick probe of one fix; it fails on an unknown id).
`direct_probe.py <url> <model>` measures an OpenAI-compatible server without Layla, which shows what Layla's own
layer costs.

## Configuration

Every path is an environment variable. The defaults suit a standard Layla install.

| Variable | Default | What |
|---|---|---|
| `LAYLA_BENCH_DIR` | `~/layla-bench` | results, logs and per-run data dirs |
| `LAYLA_BENCH_REPO` | this checkout | the Layla checkout to measure (compare a branch against master) |
| `LAYLA_BENCH_RAW` | `raw.jsonl` | result file name under `results/` |
| `LAYLA_EVAL_DUMP` | unset | a folder: each tool case's whole `/agent` reply is saved there, to read what every step did |
| `LAYLA_BENCH_PY` | the running Python | Python that runs Layla |
| `LAYLA_BENCH_Q7` | `~/.layla/models/Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf` | 7B GGUF used by most cells |
| `LAYLA_BENCH_JINX` | `~/.layla/models/jinx-20b.gguf` | gpt-oss GGUF |
| `LAYLA_BENCH_QWEN4_GGUF` | `~/.layla/models/qwen4/...-00001-of-00003.gguf` | Qwen4-35B-A3B Q4_K_M (split GGUF) |
| `LAYLA_BENCH_QWEN4_BASALT` | `~/.layla/models/basalt/Qwen4-35B-A3B-NVFP4.basalt` | Basalt pack |
| `LAYLA_BENCH_BASALT_DIR`, `LAYLA_BENCH_LLAMA_SERVER_DIR` | under `~/.layla` | engine installs |
| `LAYLA_BENCH_OLLAMA`, `OLLAMA_MODELS` | `ollama` on PATH, Ollama's default | Ollama binary and model store |
| `LAYLA_BENCH_AIRLLM_PY`, `LAYLA_BENCH_Q7_HF` | under `$LAYLA_BENCH_DIR` | separate venv with torch + airllm, and the HF safetensors model |

Ollama cells import the GGUFs above with a `FROM <file>` Modelfile (`bench-q7`, `bench-jinx`, `bench-qwen4`),
so every backend runs the same weights. AirLLM needs its own venv because it pins torch and transformers.

## Files

| File | Role |
|---|---|
| `bench.py` | orchestrator: cells, engine lifecycle, interleaving, lock, result rows |
| `engine_worker.py` | Tier A worker (one cold process per cell and round) |
| `airllm_worker.py` | Tier A worker for AirLLM, run inside its own venv |
| `fixture.py` | the workspace the tool cases read; every answer is only in these files |
| `bench_tool_cases.json` | 8 tool cases: read, grep, list, find a definition, CSV, missing file, file info |
| `long_context.txt` | ~4k-token log with one fact for the prefill probe |
| `summarize.py` | builds the report tables from a result file |
| `direct_probe.py` | the same prompts straight to a server, no Layla |
