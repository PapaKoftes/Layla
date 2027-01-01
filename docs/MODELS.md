# Models

> Full guide: [../MODELS.md](../MODELS.md) in repo root.

Layla runs GGUF models via llama.cpp. Put `.gguf` files in `models/`. Set `model_filename` in `agent/runtime_config.json`.

---

## Model router (task-based)

When `coding_model`, `reasoning_model`, or `chat_model` are set in config, `model_router` selects by task type:

| Task type | Config key |
|-----------|------------|
| coding | `coding_model` |
| reasoning | `reasoning_model` |
| chat | `chat_model` |

---

## How Layla picks a model — and how benchmarks factor in

Layla deliberately does **not** ship a table of pre-baked coding scores for all 42 models: a quality
number you have not measured on your own box is marketing, not data. Selection works in two honest
layers instead.

**1. Hardware-fit first (always).** At first run / setup, `install/model_selector.py` filters the
catalog to what your RAM / VRAM can actually run, then picks by **category** (companion vs. coding vs.
reasoning …) and **size** — the largest model that still stays responsive on your hardware. On
CPU-only that ceiling is ~9B, because a 14B drops below ~2 tok/s and interactive use suffers.

**2. Measured-benchmark refinement (after you measure).** Once some models have actually been measured
on this machine, `recommend_model()` prefers the best-**measured** one among those that fit — ranking
by stored **coding pass@1 when present, then measured speed**. With no stored benchmarks this layer is
a no-op and hardware-fit stands. (This ranking read the wrong store key until it was fixed — see
`test_benchmark_driven_selection.py::test_benchmark_uses_real_producer_key`.)

So the only benchmark numbers Layla trusts *for selection* are the ones measured on *your* box:

- **Speed (tok/s + first-token latency + memory)** — set `benchmark_on_load: true` in
  `runtime_config.json` and Layla measures each model the first time it loads
  (`services/llm/model_benchmark.run_benchmark`), writing `~/.layla/benchmarks.json`. The one-command
  installer also measures the model it provisions. View stored results at `GET /platform/models`.
- **Coding pass@1** — run the HumanEval-style harness on any installed model:

  ```bash
  python scripts/benchmark_coding.py --model models/<your-model>.gguf
  ```

  (`--self-test` scores a known-good solver with no model, to prove the harness itself.)

### Shipping-model coding benchmark

The default coder model is measured with that harness before release and recorded in the changelog:

| Model | Harness tier | Result |
|-------|--------------|--------|
| **Qwen2.5-Coder-3B (Q4)** | core (10 tasks)  | **pass@1 100% — 10/10** |
| **Qwen2.5-Coder-3B (Q4)** | hard (12 tasks)  | **pass@1 100% — 12/12** |

The general **companion** default is a Qwen2.5-3B *Instruct* build (better conversation); the
`qwen2.5-coder-*` entries are the "Best for coding" picks the selector surfaces separately. On a
CPU-only *potato* box expect tens of seconds per reply for a 3B — the quality is there, latency is the
tradeoff (see the [hardware tiers](#tier-benchmarks) for the speed range per class).

### Model catalog — the 34 shipped picks, all uncensored

Generated from `agent/models/model_catalog.json`. Every entry is jinx, abliterated (refusal direction removed) or an
uncensored finetune; `test_only_uncensored_models_are_offered.py` fails if a stock model is added. **RAM** is the
minimum Layla requires before it offers the model; entries are hardware-filtered at selection time.

### General — strong all-round capability

| Model | Size | RAM | Source | Notes |
|---|---|---|---|---|
| `qwen2.5-1.5b-abliterated-Q4_K_M` | 1.5B | 3 GB | [mradermacher/Qwen2.5-1.5B-Instruct-abliterated-GGUF](https://huggingface.co/mradermacher/Qwen2.5-1.5B-Instruct-abliterated-GGUF) | Qwen 2.5 1.5B general, abliterated. 1.0 GB. |
| `qwen2.5-3b-abliterated-Q4_K_M` | 3B | 4 GB | [mradermacher/Qwen2.5-3B-Instruct-abliterated-GGUF](https://huggingface.co/mradermacher/Qwen2.5-3B-Instruct-abliterated-GGUF) | Qwen 2.5 3B general, abliterated. 1.9 GB. |
| `dolphin-2.9.4-llama3.1-8b-Q4_K_M` | 8B | 8 GB | [cognitivecomputations/dolphin-2.9.4-llama3.1-8b-gguf](https://huggingface.co/cognitivecomputations/dolphin-2.9.4-llama3.1-8b-gguf) | Dolphin 2.9.4 Llama 3.1 8B. Uncensored, strong function calling. |
| `dolphin-3.0-llama3.1-8b-Q4_K_M` | 8B | 8 GB | [mradermacher/Dolphin3.0-Llama3.1-8B-GGUF](https://huggingface.co/mradermacher/Dolphin3.0-Llama3.1-8B-GGUF) | Dolphin 3.0 Llama 3.1 8B. Latest Dolphin series. No restrictions. |
| `hermes-3-llama-3.1-8b-Q4_K_M` | 8B | 8 GB | [bartowski/Hermes-3-Llama-3.1-8B-GGUF](https://huggingface.co/bartowski/Hermes-3-Llama-3.1-8B-GGUF) | Hermes 3 Llama 3.1 8B. Minimal refusals. Strong instruction following. |
| `hermes-3-llama-3.1-8b-Q5_K_M` | 8B | 10 GB | [bartowski/Hermes-3-Llama-3.1-8B-GGUF](https://huggingface.co/bartowski/Hermes-3-Llama-3.1-8B-GGUF) | Hermes 3 Llama 3.1 8B Q5. Higher quality. |
| `dolphin-2.9.3-mistral-nemo-12b-Q4_K_M` | 12B | 12 GB | [cognitivecomputations/dolphin-2.9.3-mistral-nemo-12b-gguf](https://huggingface.co/cognitivecomputations/dolphin-2.9.3-mistral-nemo-12b-gguf) | Dolphin 2.9.3 Mistral Nemo 12B. Uncensored. 128K context window. |
| `mistral-nemo-12b-heretic-Q4_K_S` | 12B | 12 GB | [mradermacher/Mistral-Nemo-Instruct-2407-Heretic-GGUF](https://huggingface.co/mradermacher/Mistral-Nemo-Instruct-2407-Heretic-GGUF) | Mistral Nemo 12B Heretic. Uncensored. 128K context. |
| `solar-10.7b-instruct-v1-Q4_K_M` | 10.7B | 12 GB | [TheBloke/SOLAR-10.7B-Instruct-v1.0-GGUF](https://huggingface.co/TheBloke/SOLAR-10.7B-Instruct-v1.0-GGUF) | Solar 10.7B. Strong 10B class model. Very capable for size. 12GB VRAM. |
| `qwen2.5-14b-abliterated-Q4_K_M` | 14B | 14 GB | [mradermacher/Qwen2.5-14B-Instruct-abliterated-GGUF](https://huggingface.co/mradermacher/Qwen2.5-14B-Instruct-abliterated-GGUF) | Qwen 2.5 14B general, abliterated (huihui-ai). 9.0 GB. |
| `jinx-20b-Q2_K` | 20B | 16 GB | [Jinx-org/Jinx-gpt-oss-20b-GGUF](https://huggingface.co/Jinx-org/Jinx-gpt-oss-20b-GGUF) | Jinx 20B Q2. Fits 8GB VRAM. Quality tradeoff. |
| `mistral-small-24b-instruct-Q4_K_M` | 24B | 20 GB | [bartowski/Mistral-Small-24B-Instruct-2501-GGUF](https://huggingface.co/bartowski/Mistral-Small-24B-Instruct-2501-GGUF) | Mistral Small 24B. Open weights, low restrictions. 16GB VRAM sweet spot. |
| `jinx-20b-Q4_K_M` | 20B | 24 GB | [Jinx-org/Jinx-gpt-oss-20b-GGUF](https://huggingface.co/Jinx-org/Jinx-gpt-oss-20b-GGUF) | Jinx 20B. No restrictions. Default pick. 12GB+ VRAM or 24GB RAM. |
| `jinx-20b-Q5_K_M` | 20B | 28 GB | [Jinx-org/Jinx-gpt-oss-20b-GGUF](https://huggingface.co/Jinx-org/Jinx-gpt-oss-20b-GGUF) | Jinx 20B Q5. Best quality tier for 14GB VRAM. |

### Coding — code generation, debugging, refactor

| Model | Size | RAM | Source | Notes |
|---|---|---|---|---|
| `qwen2.5-coder-1.5b-abliterated-Q4_K_M` | 1.5B | 3 GB | [bartowski/Qwen2.5-Coder-1.5B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-1.5B-Instruct-abliterated-GGUF) | Qwen 2.5 Coder 1.5B, abliterated. 1.1 GB. |
| `qwen2.5-coder-3b-abliterated-Q4_K_M` | 3B | 4 GB | [bartowski/Qwen2.5-Coder-3B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-3B-Instruct-abliterated-GGUF) | Qwen 2.5 Coder 3B, abliterated (huihui-ai). 1.9 GB. Lite default for CPU-only laptops. |
| `qwen2.5-coder-7b-abliterated-Q4_K_M` | 7B | 8 GB | [bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF) | Qwen 2.5 Coder 7B, abliterated (huihui-ai). Code specialist, 4.7 GB. Scored 88% of agent tasks on llama-server/Ollama (docs/BACKEND_BENCHMARK_2026-12.md, stock weights). |
| `qwen2.5-coder-14b-abliterated-Q4_K_M` | 14B | 14 GB | [bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF) | Qwen 2.5 Coder 14B, abliterated (huihui-ai). 9.0 GB, 12 GB VRAM. |
| `deepseek-coder-v2-lite-instruct-Q4_K_M` | 16B | 16 GB | [bartowski/DeepSeek-Coder-V2-Lite-Instruct-GGUF](https://huggingface.co/bartowski/DeepSeek-Coder-V2-Lite-Instruct-GGUF) | DeepSeek Coder V2 Lite 16B (MoE). Elite code model, 236B params active 16B. 16GB VRAM. |
| `qwen2.5-coder-32b-abliterated-Q4_K_M` | 32B | 28 GB | [bartowski/Qwen2.5-Coder-32B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-32B-Instruct-abliterated-GGUF) | Qwen 2.5 Coder 32B, abliterated (huihui-ai). 19.9 GB, 24 GB VRAM. |

### Reasoning — math, logic, step-by-step (DeepSeek R1 family)

| Model | Size | RAM | Source | Notes |
|---|---|---|---|---|
| `deepseek-r1-distill-llama-8b-Q4_K_M` | 8B | 8 GB | [bartowski/DeepSeek-R1-Distill-Llama-8B-GGUF](https://huggingface.co/bartowski/DeepSeek-R1-Distill-Llama-8B-GGUF) | DeepSeek R1 Distill Llama 8B. Reasoning on Llama base. 8GB VRAM. |
| `deepseek-r1-distill-qwen-7b-Q4_K_M` | 7B | 8 GB | [bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF](https://huggingface.co/bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF) | DeepSeek R1 Distill Qwen 7B. Reasoning/math/coding on mid-range hardware. |
| `deepseek-r1-distill-qwen-14b-Q4_K_M` | 14B | 14 GB | [bartowski/DeepSeek-R1-Distill-Qwen-14B-GGUF](https://huggingface.co/bartowski/DeepSeek-R1-Distill-Qwen-14B-GGUF) | DeepSeek R1 Distill Qwen 14B. Best reasoning below 16GB VRAM. Math, analysis, code. |
| `deepseek-r1-distill-qwen-32b-Q4_K_M` | 32B | 28 GB | [bartowski/DeepSeek-R1-Distill-Qwen-32B-GGUF](https://huggingface.co/bartowski/DeepSeek-R1-Distill-Qwen-32B-GGUF) | DeepSeek R1 Distill Qwen 32B. Elite reasoning. 24GB VRAM. |
| `deepseek-r1-distill-llama-70b-Q4_K_M` | 70B | 48 GB | [bartowski/DeepSeek-R1-Distill-Llama-70B-GGUF](https://huggingface.co/bartowski/DeepSeek-R1-Distill-Llama-70B-GGUF) | DeepSeek R1 Distill Llama 70B. Maximum reasoning quality. 40GB+ VRAM. |

### Creative — roleplay, fiction, long-form writing

| Model | Size | RAM | Source | Notes |
|---|---|---|---|---|
| `lumimaid-v0.2-12b-Q4_K_M` | 12B | 12 GB | [bartowski/Lumimaid-v0.2-12B-GGUF](https://huggingface.co/bartowski/Lumimaid-v0.2-12B-GGUF) | Lumimaid 12B. Uncensored creative/companion. Strong character work. |

### Fast — under 8 GB; for low-end machines

| Model | Size | RAM | Source | Notes |
|---|---|---|---|---|
| `qwen2.5-coder-0.5b-abliterated-Q4_K_M` | 0.5B | 1 GB | [bartowski/Qwen2.5-Coder-0.5B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-0.5B-Instruct-abliterated-GGUF) | Qwen 2.5 Coder 0.5B, abliterated. 0.4 GB: the smallest model, for 2 GB machines. |
| `tinydolphin-1.1b-Q4_K_M` | 1.1B | 3 GB | [v8karlo/UNCENSORED-TinyDolphin-2.8.1-1.1b-Q4_K_M-GGUF](https://huggingface.co/v8karlo/UNCENSORED-TinyDolphin-2.8.1-1.1b-Q4_K_M-GGUF) | TinyDolphin 1.1B. Uncensored. 3GB RAM. Old/slow PCs. |
| `dolphin-2.6-mistral-7b-Q3_K_M` | 7B | 5 GB | [TheBloke/dolphin-2.6-mistral-7B-GGUF](https://huggingface.co/TheBloke/dolphin-2.6-mistral-7B-GGUF) | Dolphin 2.6 Mistral 7B Q3. 5GB VRAM. Smallest full uncensored. |
| `dolphin-2.6-mistral-7b-Q4_K_M` | 7B | 6 GB | [TheBloke/dolphin-2.6-mistral-7B-GGUF](https://huggingface.co/TheBloke/dolphin-2.6-mistral-7B-GGUF) | Dolphin 2.6 Mistral 7B. Fast, uncensored. 6GB VRAM. |

### Flagship — 40 GB+; maximum quality

| Model | Size | RAM | Source | Notes |
|---|---|---|---|---|
| `dolphin-2.9-llama3-70b-Q2_K` | 70B | 32 GB | [bartowski/dolphin-2.9.1-llama-3-70b-GGUF](https://huggingface.co/bartowski/dolphin-2.9.1-llama-3-70b-GGUF) | Dolphin 2.9 Llama 3 70B Q2. 32GB system RAM. Quality tradeoff. |
| `dolphin-2.9-llama3-70b-Q4_K_M` | 70B | 40 GB | [bartowski/dolphin-2.9.1-llama-3-70b-GGUF](https://huggingface.co/bartowski/dolphin-2.9.1-llama-3-70b-GGUF) | Dolphin 2.9 Llama 3 70B. Flagship uncensored. 40GB+ VRAM. |
| `hermes-3-llama-3.1-70b-uncensored-Q4_K_M` | 70B | 40 GB | [mradermacher/Hermes-3-Llama-3.1-70B-Uncensored-GGUF](https://huggingface.co/mradermacher/Hermes-3-Llama-3.1-70B-Uncensored-GGUF) | Hermes 3 Llama 3.1 70B Uncensored. No restrictions. 40GB+ VRAM. |
| `qwen2.5-72b-abliterated-Q4_K_M` | 72B | 48 GB | [mradermacher/Qwen2.5-72B-Instruct-abliterated-GGUF](https://huggingface.co/mradermacher/Qwen2.5-72B-Instruct-abliterated-GGUF) | Qwen 2.5 72B general, abliterated (huihui-ai). 47 GB. |

## Dynamic Hardware Optimization

Layla detects your hardware at startup and sets optimal inference parameters
automatically via `services/hardware_probe.py`.

### What it does

1. **Probes** RAM, CPU cores, GPU (CUDA/Metal), and model file size
2. **Classifies** your system into a tier: `potato / standard / performance / high_end`
3. **Recommends** `n_ctx`, `n_batch`, `n_threads`, `n_gpu_layers`, `flash_attn`, etc.
4. **Applies** recommendations as defaults -- your `runtime_config.json` values override them
5. **Injects** a capability summary into every system prompt so Layla knows what she can do

### Tier benchmarks

| Tier | RAM | GPU | Recommended n_ctx | Expected speed |
|------|-----|-----|-------------------|----------------|
| potato | <8 GB | None | 2048 | ~3-8 tok/s |
| standard | 8-16 GB | None | 4096 | ~8-20 tok/s |
| performance | 16-32 GB | >=4 GB VRAM | 4096 | ~20-60 tok/s |
| high_end | 32+ GB | >=8 GB VRAM | 8192 | ~60+ tok/s |

### No manual tuning needed

You only need to set `model_filename` in `runtime_config.json`.
Everything else is computed from your hardware.  You can still override any
setting explicitly -- hardware defaults never overwrite config-file values.

### Known constraints

- `speculative_decoding_enabled` is **always forced false** by the probe.
  There is a llama-cpp-python <=0.3.16 bug where `draft_model` forces
  `_logits_all=True` but the `scores` array stays sized `(n_batch, vocab)`,
  causing a broadcast crash on any prompt longer than `n_batch` tokens.
  The probe includes a post-load resize guard, but disabling speculative
  decoding is the safest default until the bug is fixed upstream.
- `flash_attn` is only enabled on GPU tiers (`performance`, `high_end`)
  to avoid issues on CPU-only builds.
