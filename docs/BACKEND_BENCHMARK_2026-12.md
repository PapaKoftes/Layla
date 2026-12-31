# Backend benchmark — December 2026

Which inference backends Layla should keep, measured rather than argued. Every backend Layla can talk to was
run on one machine, through Layla's own code, scored on whether the agent actually got the work done. The run
found nine bugs; 1.7.8 fixes them, and the same harness was re-run on the fixed code.

- **Harness:** [agent/eval/backend_bench/](../agent/eval/backend_bench/README.md) (in the repo, reproducible)
- **Baseline code:** `ef8470ac` (`v1.7.7` plus docs). **Fixed code:** branch `fix/v1.7.8`.
- **Machine:** RTX 5060 Ti 16 GB (Blackwell, sm_120), 31 GB RAM, NVMe, Windows 11. A browser and other everyday
  apps were open, as on a real desk.

## Summary

| Backend | Status | Why |
|---|---|---|
| **Basalt** (managed, OpenAI-compatible) | **Recommended** | best on every measure: 92% of agent tasks, 147 tok/s, 4.3k tok/s prefill |
| **llama-server** (managed, OpenAI-compatible) | Keep | 88% on a 7B; the general fallback engine. Big MoE models fixed in 1.7.8 |
| **llama.cpp in-process** | Keep, default for new installs | fastest start (3 s), no extra program. Was 51% because of a missing chat template; see the fix results |
| **Ollama** | Keep, **optional** | 88% on a 7B and the fastest 7B engine (83 tok/s). Its engine crashed on two larger models on this GPU |
| **LiteLLM** | Keep, **optional** (cloud or several providers) | 128 tok/s in front of Basalt (13% overhead). Three bugs fixed in 1.7.8 |
| **AirLLM** | Under review | not an agent backend: only the `/intelligence/airllm/*` routes reach it. Speed below |
| **ONNX** | Not measured | `onnxruntime-genai` not installed, no ONNX model |

## In plain words: what each setup feels like

"Tasks finished" is out of 10 everyday jobs: read a file and quote it, find a setting, count rows in a
spreadsheet, recall something you said, answer a question. A task only counts if Layla really opened the file or
ran the tool, not if she guessed. "Reply speed" compares with reading: people read about 4–5 words a second.

| Setup | Tasks finished (of 10) | Reply speed | First reply after starting | What it's like |
|---|---|---|---|---|
| **Basalt + Qwen4-35B** (recommended, 16 GB NVIDIA Blackwell) | **9** | ~110 words/s, a page in about 3 seconds | 20 s | A capable assistant: reads, searches and answers correctly almost every time, faster than you can read |
| **7B model on llama-server, Ollama or LiteLLM** (any 8 GB GPU) | **9** | ~55–60 words/s | 5–9 s | Nearly as reliable on everyday tasks, about half the speed; less depth on hard reasoning and long code |
| **7B model in-process** (default install, after 1.7.8) | **9** | ~50 words/s | 3 s | Same as above with nothing extra to install. Before 1.7.8 it finished only **5**: it kept repeating the same tool call |
| **jinx-20b in-process** (uncensored, 16 GB GPU) | **7** | ~25 words/s, slower than the others but still faster than reading | 7 s | Answers anything, but skips tools more often; long documents are slow to take in (175 tokens/s, about 25 s for a 4k-token file) |
| **Qwen4-35B on llama-server** (non-Blackwell 16 GB+ GPU) | **8** | ~5 words/s before 1.7.8, about reading speed | 42 s | Smart but sluggish before the fix; 1.7.8 should be several times faster (not measured yet, see below) |
| **Ollama or LiteLLM with no local model file** | **1** before 1.7.8, **9** after | as the model behind them | — | Before 1.7.8 Layla refused to chat at all on these setups |
| **AirLLM** | not an agent setup | measuring 2027-01-01 | measuring 2027-01-01 | Runs a model bigger than your GPU by loading it one layer at a time; expected to be too slow for chat, measured overnight |

The test models: the 7B is Qwen2.5-Coder-7B and was measured with stock weights; Layla now ships its abliterated
version. jinx-20b is uncensored by design. Basalt ran the official Qwen4 pack; the abliterated pack Layla now
recommends is being measured (results to follow). The pack's publisher reports it refuses 0–10% of prompts that
the original refuses, with near-identical answers otherwise.

## Methodology

Two tiers, one harness, the same weights wherever two backends can load them.

| | Tier A: engine | Tier B: product |
|---|---|---|
| **Question** | How fast is this backend through Layla? | Does the agent finish real tasks with it? |
| **Runs** | a fresh process per cell and round, calling `llm_gateway.run_completion`, the entry point the product uses | a real Layla server per cell and round, isolated data dir, `POST /agent` |
| **Cases** | chat (160 tokens), code (260 tokens), prefill (a ~4k-token log, one-word answer) | 17: the 9-case capability golden set + 8 tool cases on a fixture workspace |
| **Measures** | cold start to first reply, time to first token, generation tok/s, prefill tok/s, peak VRAM and RAM | pass rate per kind (qa, tool, grounding, memory), seconds per case |
| **Scoring** | tokens counted with tiktoken `o200k` on the output text, the same for every engine | a tool case passes only if the expected tool **actually ran** (`state.steps`) **and** the reply holds a value found only in the fixture files |

Rules, from the hard-won ones in [AGENTS.md](../AGENTS.md):

- **3 interleaved rounds.** Each round runs every cell, starting one cell later, so a warming laptop spreads
  drift over all cells. Tables show mean (min-max).
- **No caches.** `response_cache_enabled` and `completion_cache_enabled` are off. A cached replay is not a sample.
- **Probes check themselves.** Every worker asserts which config file it loaded and which backend the router
  resolved. A cell that ran on the wrong backend is an error, not a number.
- **Same weights.** Ollama imports the very GGUF the other cells load (`FROM <file>` Modelfile).
- **One run at a time.** A lock file makes a second run wait.

**Limits:**
- One machine, one GPU family.
- 17 product cases measure agent basics (read, search, list, recall, answer), not long coding sessions.
- Free RAM varied with what else was open, which matters to Basalt (see below).
- `llamaserver-qwen4` ran one Tier B round, because each case takes over a minute there.

## Tier A — engine speed

Mean (min-max) over 3 rounds. Each round is a cold start.

| Backend | Model | Cold start (s) | Generation (tok/s) | First token (s) | Prefill (tok/s) | Peak VRAM (GB) |
|---|---|---|---|---|---|---|
| **Basalt** | Qwen4-35B-A3B NVFP4 | 20.4 (19.4-22.1) | **146.9** (123.2-160.0) | 0.17 | **4259** | 14.9 |
| LiteLLM → Basalt | same | 8.2 (7.8-8.7)¹ | 127.9 (108.2-153.9) | 0.18 | 4127 | 14.9 |
| Ollama | Qwen2.5-Coder-7B Q4_K_M | 4.5 (4.1-5.0) | 82.6 (79.8-84.2) | 0.04 | 3380 | 5.8 |
| llama-server | Qwen2.5-Coder-7B Q4_K_M | 8.8 (8.3-9.6) | 75.4 (74.2-77.1) | 0.04 | 3259 | 5.7 |
| llama.cpp in-process | Qwen2.5-Coder-7B Q4_K_M | **3.0** (2.7-3.3) | 68.9 (66.0-72.5) | 0.05 | 2991 | 5.6 |
| llama.cpp in-process | jinx-20b (gpt-oss) | 7.0 (6.8-7.2) | 35.5 (30.2-42.4) | 0.09 | 175 | 15.5 |
| llama-server | Qwen4-35B-A3B Q4_K_M | 42.3 (33.7-57.5) | 7.0 (6.2-7.4)² | 0.77 | 136 | 15.5 |
| Ollama | jinx-20b, Qwen4 | — | — | — | — | — |
| AirLLM | Qwen2.5-Coder-7B fp16 | runs 2027-01-01 | runs 2027-01-01 | — | — | — |

¹ Basalt was already running for the LiteLLM cells, so their cold start is LiteLLM's own.
² Caused by Layla's launch flags; fixed in 1.7.8 (see bug 6).

A direct probe of Basalt without Layla (`direct_probe.py`) was within 0–15% of these numbers, so Layla's own
layer costs little.

## Tier B — agent tasks

17 cases, 3 rounds, on the baseline code.

| Backend | Model | Pass rate | qa | tool | grounding | memory | Median s/case |
|---|---|---|---|---|---|---|---|
| **Basalt** | Qwen4-35B-A3B NVFP4 | **92.1%** (88.2-94.1) | 6/6 | 29/33 | 6/6 | 6/6 | 3.3 |
| llama-server | Qwen2.5-Coder-7B | 88.2% | 6/6 | 27/33 | 6/6 | 6/6 | 5.6 |
| Ollama, GGUF also on disk³ | Qwen2.5-Coder-7B | 88.2% | 6/6 | 27/33 | 6/6 | 6/6 | 2.7 |
| llama-server | Qwen4-35B-A3B Q4_K_M | 82.4% (1 round) | 2/2 | 8/11 | 2/2 | 2/2 | 71.9 |
| llama.cpp in-process | jinx-20b | 72.6% (64.7-76.5) | 6/6 | 19/33 | 6/6 | 6/6 | 27.7 |
| LiteLLM → Basalt, GGUF on disk³ | Qwen4 NVFP4 | 66.7% (11.8-94.1)⁴ | 6/6 | 20/33 | 4/6 | 4/6 | 4.4 |
| llama.cpp in-process | Qwen2.5-Coder-7B | **51.0%** (47.1-52.9) | 6/6 | 12/33 | 3/6 | 5/6 | 18.0 |
| Ollama, no GGUF | Qwen2.5-Coder-7B | 11.8% | 6/6 | 0/33 | 0/6 | 0/6 | — |
| LiteLLM, no GGUF | Qwen4 NVFP4 | 11.8% | 6/6 | 0/33 | 0/6 | 0/6 | — |

³ A GGUF on disk (never loaded) got past the readiness bug, so the model itself could be scored.
⁴ Rounds 1 and 3 scored 94%; in round 2, one Basalt low-RAM refusal opened LiteLLM's circuit breaker and the
next 15 cases failed instantly (bug 5).

**How to read it:**
- The same 7B scored 51% in-process and 88% through llama-server or Ollama. That gap was the prompt format,
  not the engine.
- Two cases failed nearly everywhere. `tool-memory-search` failed on all backends (0/31 runs); that was routing,
  fixed in 1.7.8. `b-grep-config` passed only on Qwen4; it remains open.

## Bugs found and what 1.7.8 does

| # | Bug | Measured effect | Fix in 1.7.8 |
|---|---|---|---|
| 1 | In-process GGUFs got raw text with no chat template (only gpt-oss had one) | same 7B: 51% vs 88% | the prompt becomes one user turn in the GGUF's own template, as llama-server does |
| 2 | Readiness only counted `llama_server_url`, so Ollama-only and LiteLLM-only installs got 503 `no_model` | 2/17 | readiness asks the router which backend runs |
| 3 | `inference_backend: litellm` sent `remote_model_name` ("llama3.1") as the LiteLLM model | 0/3, "LLM Provider NOT provided" | `litellm_default_model` owns the LiteLLM model |
| 4 | LiteLLM couldn't be pointed at a server | only via the `OPENAI_API_BASE` environment variable | new `litellm_api_base`, used for the default model only |
| 5 | One short outage opened LiteLLM's breaker for 5 minutes even with a single provider | 15 cases in a row refused | an open circuit only moves the provider to the back of the queue |
| 6 | llama-server started with `-ngl 999`, forcing a 33 GB MoE onto a 16 GB card | 7 tok/s, 42 s cold | llama-server's own fitting (`-ngl auto`, `--fit on`) |
| 7 | An Ollama failure reached the operator as an empty reply | blank answers when its engine crashed | the error is shown, with the server's reason |
| 8 | "Search your memory for ..." was taken as a plain question: the quick-answer shortcut skipped the agent, and in the agent a 7B copied a "no tool needed" example | 0/31 runs searched | an explicit lookup skips the shortcut and runs `search_memories` first: **12/12** live runs pass |
| 10 | `read_file` on a folder answered only "Not a file" | the 7B retried it 11 times and never found `config/settings.ini` | the error lists the folder and names a file to read: `b-grep-config` **6/6** live runs pass |
| 11 | `remote_model_name` defaulted to "llama3.1" in one file and "layla" in another; the first always won | an OpenAI-compatible server got "llama3.1"; LAN discovery advertised a model the machine did not have | empty by default; the per-backend rule in `inference_router` owns the name |
| 9 | Ollama's bundled engine (0.40.26) crashes loading jinx-20b and Qwen4 on Blackwell | `0xc0000409`, CUDA error | not Layla's code; documented in [OLLAMA.md](../OLLAMA.md) |
| 12 | `grep_code` ignored the model's search pattern and searched for the last word of the message | "...Search the files, don't guess." searched for `guess.` on every backend; replies said no file sets the value, or made one up | the model's `pattern` and folder are used; a wrong `file_glob` (`*.py` for an `.ini`) widens to every file |
| 13 | "Search the files" was routed as a web search, as a "chat" turn told to prefer answering | no file-search tool was even offered; jinx-20b answered "config.json" from nothing | asking where something is in the workspace offers `grep_code`/`glob_files` and runs `grep_code` first |
| 14 | On llama-server, gpt-oss models (jinx-20b) rejected every grammar-constrained decision: `HTTP 500 ... peg-native format` | no tool ran on llama-server with jinx-20b: 0/2 | where the chat endpoint rejects grammar output, decisions use `/apply-template` + `/completion` |
| 15 | A model re-read a file it had just read, up to 10 times, until a limit ended the turn | `b-grep-config` 32-38 s in-process | after one blocked repeat she answers: 11-12 s |
| 16 | With nothing saved, a model searched memory 3-4 times with reworded queries | 6.8-9.3 s for "nothing found" | after two empty memory searches she answers |

Each fix has a unit test, checked by mutation: undo the fix and the test fails. The tests mock the model, so the
proof that a fix works is the re-run below.

## After the fixes

Same harness, same cases, 3 interleaved rounds, on `fix/v1.7.8`. All cells run Qwen2.5-Coder-7B Q4_K_M, which
needs little RAM.

| Backend | Before (master) | After, 3 rounds | Median s/case before → after | What changed |
|---|---|---|---|---|
| llama.cpp in-process | 51.0% (47.1-52.9) | **88.2%** (15/17 every round) | 18.0 → **6.4** | the GGUF's chat template is applied (bug 1) |
| llama-server | 88.2% | 88.2% (15/17 every round) | 5.6 → 5.3 | no regression |
| Ollama, no GGUF on disk | 11.8% | **88.2%** (15/17 every round) | — → 2.7 | readiness asks the router (bug 2) |
| LiteLLM → Ollama, no GGUF | did not run | **88.2%** (15/17 every round) | — → 2.7 | bugs 2-5 |

Zero spread: all 12 cell-rounds scored the same. Every cell failed the same two cases, so they were not
backend problems. Both were then traced through the live logs and fixed (bugs 8 and 10), and re-run on in-process
and llama-server, 3 rounds each:

| Case | Before the fix | After |
|---|---|---|
| `tool-memory-search` ("Search your saved memory for ...") | 1/12 searched | **6/6** |
| `b-grep-config` ("Which file sets max_spindle_rpm?") | 1/12 | **6/6** |

So the 7B on these backends now finishes all 17 cases. Those two passes then turned out to rest on luck: the 7B
avoided `grep_code`, which was broken (bug 12). jinx-20b, which does use it, showed the rest (bugs 12-16). After
fixing them, 3 interleaved rounds, these two cases:

| Backend + model | `b-grep-config` before → after | `tool-memory-search` before → after |
|---|---|---|
| llama-server, jinx-20b | 0/2, invented the file → **3/3**, 9 s | 0/2 → **3/3**, 9-10 s |
| in-process, jinx-20b | 0/2, invented the file → **3/3**, 32-37 s | 2/2 → **3/3** |
| llama-server, Qwen2.5-Coder-7B | 3/3 → **3/3**, 13 s → 5-6 s | 3/3, 6.8-9.3 s → **3/3**, 4.3-6.5 s |
| in-process, Qwen2.5-Coder-7B | 3/3 → **3/3**, 32-38 s → 10-12 s | 3/3, 4.3-4.8 s → 3/3, same |

Every config answer now names `config/settings.ini` and the right value, 18000. The earlier tool counts on this page
counted each tool twice (the eval read both the step list and its summary); they are counted once now.

## The new default models in CI

The real-model CI jobs, one run each, on GitHub's CPU runners: master's last nightly (stock models) against this
branch (abliterated models, the same sizes):

| Check | Stock (SmolLM2-360M; Qwen2.5-Coder-3B) | Abliterated (Qwen2.5-Coder-0.5B; Coder-3B) |
|---|---|---|
| Capability eval, 4 cases (tool, grounding, memory, qa) | 2/4 | **4/4** |
| Driven tool verification: tool picked / tool verified, of 10 | 1 / 0 | **2 / 1** |
| Golden Q&A set, floor 20% | 47% | 40% (one case of ~15; single run) |
| Coding pass@1, 3B, core floor 60% / hard floor 50% | passes | passes |

The smallest abliterated model is at least as capable as the model it replaced on the agent checks. The golden
Q&A difference is within one case.

## Still open

- The bug 6 speed-up on Qwen4 is not measured yet: llama-server with experts in RAM needs about 16 GB free, which
  the machine didn't have during this run. On a 7B that fits the card, speed is unchanged (~80 tok/s, 3 rounds
  each way).
- LiteLLM can be switched on two ways, on purpose: `litellm_enabled` (falls back to the local model when LiteLLM
  fails) or `inference_backend: "litellm"` (no fallback). Both use `litellm_default_model`.
- Basalt slows when free RAM is short (108–160 tok/s here, versus 210+ on an idle machine) and refuses requests
  under 2 GB free. Close heavy apps for best speed.
- The abliterated models Layla now ships (0.5B, 3B, 7B) and the abliterated Basalt pack are not downloaded yet, so
  they are not measured here. jinx-20b (uncensored) is; the Qwen2.5-Coder-7B rows used stock weights, as a
  comparison.

## Reproduce

```powershell
python agent/eval/backend_bench/bench.py --tier A --rounds 3
python agent/eval/backend_bench/bench.py --tier B --rounds 3
python agent/eval/backend_bench/summarize.py
```

Model paths, the engine installs and the checkout to measure are environment variables; see the
[harness README](../agent/eval/backend_bench/README.md). To compare a branch with master, run the same cells with
`LAYLA_BENCH_REPO` pointing at each checkout and `LAYLA_BENCH_RAW` naming a separate result file.
