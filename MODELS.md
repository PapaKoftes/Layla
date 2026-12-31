# ∴ Model Guide — Which GGUF to Download

Layla runs any GGUF-format model via llama.cpp.  
Pick the right one for your hardware. Put the `.gguf` file in a `models/` folder Layla scans: **repo root** `models/` (next to `agent/`) for dev/source installs, or **`%LOCALAPPDATA%\\Layla\\models`** (Windows) / under **`LAYLA_DATA_DIR/models`** when the launcher/installer sets a per-user data directory. Optional `models_dir` in `runtime_config.json` overrides the primary directory; setup still merges listings from those roots.

**Very tight hardware:** Use a small Tier 3–4 model *and* apply **potato mode** (Web UI → Settings → *Apply potato preset*, or `POST /settings/preset` with `{"preset":"potato"}`). See [docs/POTATO_MODE.md](docs/POTATO_MODE.md).

**Curated links** (VRAM calculators, benchmarks, discovery lists): [docs/EXTERNAL_RESOURCES.md](docs/EXTERNAL_RESOURCES.md).

---

## How to pick

**Rule of thumb:**
- You need the model to fit in your **GPU VRAM** (or RAM if CPU-only).
- Q4_K_M = best balance of size vs quality. Q5_K_M = slightly better, slightly larger. Q8 = near-lossless, largest.
- Bigger parameter count = smarter, but slower and needs more memory.

---

**Every model here is uncensored**: jinx, abliterated (refusal direction removed), or an uncensored finetune
(Dolphin, Hermes, Heretic). Layla's catalog (`agent/models/model_catalog.json`) holds only these, and the first-run
picker downloads the best one that fits. A test (`test_only_uncensored_models_are_offered.py`) keeps stock models out.

How capable each tier feels in practice, measured: [docs/BACKEND_BENCHMARK_2026-12.md](docs/BACKEND_BENCHMARK_2026-12.md).

## Tier 0 — NVIDIA Blackwell (RTX 50-series), 16 GB+ VRAM, 32 GB RAM — recommended

The fastest and most capable setup Layla supports: finished 9 of 10 benchmark tasks at ~110 words/s. Runs on the
**Basalt** engine, which Layla manages (`model_server_engine: "basalt"`).

| Model | Size | Link |
|---|---|---|
| **Qwen4-35B-A3B abliterated, NVFP4 Basalt pack** | 34.4 GB | [SC117/Qwen4-35B-A3B-abliterated-Basalt](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt) (file `Qwen4-35B-A3B-abliterated-NVFP4.basalt`; check `SHA256SUMS.txt`) |

Other GPUs with 16 GB+ use the same model as a GGUF on **llama-server** (`model_server_engine: "llama_server"`):
[SC117/Qwen4-35B-A3B-abliterated-UD-GGUF](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF), `UD-Q4_K_M` (2 files, 35 GB).
llama-server keeps the experts in RAM, so it needs ~32 GB RAM. The in-process engine can't load Qwen4.

## Tier 1 — Big GPU (24 GB+ VRAM) or 64 GB+ RAM

| Model | Size | Link |
|---|---|---|
| **Qwen2.5-72B-Instruct abliterated Q4_K_M** | 47 GB | [mradermacher/Qwen2.5-72B-Instruct-abliterated-GGUF](https://huggingface.co/mradermacher/Qwen2.5-72B-Instruct-abliterated-GGUF) |
| **Hermes-3-Llama-3.1-70B-Uncensored Q4_K_M** | ~43 GB | [mradermacher/Hermes-3-Llama-3.1-70B-Uncensored-GGUF](https://huggingface.co/mradermacher/Hermes-3-Llama-3.1-70B-Uncensored-GGUF) |
| **Qwen2.5-Coder-32B-Instruct abliterated Q4_K_M** *(coding)* | 19.9 GB | [bartowski/Qwen2.5-Coder-32B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-32B-Instruct-abliterated-GGUF) |
| **Dolphin-2.9.1-Llama-3-70B Q4_K_M** | ~42 GB | [bartowski/dolphin-2.9.1-llama-3-70b-GGUF](https://huggingface.co/bartowski/dolphin-2.9.1-llama-3-70b-GGUF) |

## Tier 2 — 12–16 GB VRAM or 32 GB RAM

| Model | Size | Link |
|---|---|---|
| **jinx-gpt-oss-20b Q4_K_M** (uncensored gpt-oss) | ~12 GB | [Jinx-org/Jinx-gpt-oss-20b-GGUF](https://huggingface.co/Jinx-org/Jinx-gpt-oss-20b-GGUF) |
| **Qwen2.5-Coder-14B-Instruct abliterated Q4_K_M** *(coding)* | 9.0 GB | [bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-14B-Instruct-abliterated-GGUF) |
| **Qwen2.5-14B-Instruct abliterated Q4_K_M** | 9.0 GB | [mradermacher/Qwen2.5-14B-Instruct-abliterated-GGUF](https://huggingface.co/mradermacher/Qwen2.5-14B-Instruct-abliterated-GGUF) |
| **Mistral-Nemo-Instruct-2407 Heretic Q4_K_S** | ~7 GB | [mradermacher/Mistral-Nemo-Instruct-2407-Heretic-GGUF](https://huggingface.co/mradermacher/Mistral-Nemo-Instruct-2407-Heretic-GGUF) |

## Tier 3 — 6–8 GB VRAM or 16 GB RAM

Finished 9 of 10 benchmark tasks (stock weights of the same 7B) at ~50–60 words/s.

| Model | Size | Link |
|---|---|---|
| **Qwen2.5-Coder-7B-Instruct abliterated Q4_K_M** | 4.7 GB | [bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-7B-Instruct-abliterated-GGUF) |
| **Dolphin3.0-Llama3.1-8B Q4_K_M** | ~4.9 GB | [mradermacher/Dolphin3.0-Llama3.1-8B-GGUF](https://huggingface.co/mradermacher/Dolphin3.0-Llama3.1-8B-GGUF) |
| **Hermes-3-Llama-3.1-8B Q4_K_M** | ~4.9 GB | [bartowski/Hermes-3-Llama-3.1-8B-GGUF](https://huggingface.co/bartowski/Hermes-3-Llama-3.1-8B-GGUF) |

## Tier 4 — 4 GB VRAM or 8 GB RAM (CPU-only laptops)

| Model | Size | Link |
|---|---|---|
| **Qwen2.5-Coder-3B-Instruct abliterated Q4_K_M** (lite default) | 1.9 GB | [bartowski/Qwen2.5-Coder-3B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-3B-Instruct-abliterated-GGUF) |
| **Qwen2.5-3B-Instruct abliterated Q4_K_M** | 1.9 GB | [mradermacher/Qwen2.5-3B-Instruct-abliterated-GGUF](https://huggingface.co/mradermacher/Qwen2.5-3B-Instruct-abliterated-GGUF) |

## Tier 5 — 2–4 GB RAM (old laptop, Pi)

| Model | Size | Link |
|---|---|---|
| **Qwen2.5-Coder-1.5B-Instruct abliterated Q4_K_M** | 1.1 GB | [bartowski/Qwen2.5-Coder-1.5B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-1.5B-Instruct-abliterated-GGUF) |
| **TinyDolphin-2.8.1-1.1B Q4_K_M** | ~0.7 GB | [v8karlo/UNCENSORED-TinyDolphin-2.8.1-1.1b-Q4_K_M-GGUF](https://huggingface.co/v8karlo/UNCENSORED-TinyDolphin-2.8.1-1.1b-Q4_K_M-GGUF) |
| **Qwen2.5-Coder-0.5B-Instruct abliterated Q4_K_M** (smallest) | 0.4 GB | [bartowski/Qwen2.5-Coder-0.5B-Instruct-abliterated-GGUF](https://huggingface.co/bartowski/Qwen2.5-Coder-0.5B-Instruct-abliterated-GGUF) |

Abliterated models are third-party uploads. The links above are the most-downloaded abliterated GGUF of each
model (bartowski, mradermacher, SC117), each built from huihui-ai's abliteration. Abliteration removes refusals;
it can cost a little accuracy, which the benchmark doc tracks.

---

## How to download

### Option 1 — Browser
Go to any HuggingFace link above → click **Files and versions** → download the `.gguf` file.

### Option 2 — Command line (huggingface_hub)
```bash
pip install huggingface_hub
python -c "from huggingface_hub import hf_hub_download; hf_hub_download(repo_id='bartowski/Qwen2.5-7B-Instruct-GGUF', filename='Qwen2.5-7B-Instruct-Q5_K_M.gguf', local_dir='models/')"
```

### Option 3 — wget / curl
```bash
# Example (replace URL with the direct download link from HuggingFace)
wget -P models/ "https://huggingface.co/.../resolve/main/model.Q4_K_M.gguf"
```

---

## After downloading

1. Move the `.gguf` file into the `models/` folder at the repo root.
2. Run `agent/first_run.py` (or edit `agent/runtime_config.json` directly):
   ```json
   {
     "model_filename": "Qwen2.5-7B-Instruct-Q5_K_M.gguf"
   }
   ```
3. Launch Layla: `START.bat` (Windows) or `bash start.sh` (Linux/macOS).

---

## Performance tuning in `agent/runtime_config.json`

```json
{
  "model_filename": "your-model.gguf",
  "n_ctx": 4096,
  "n_gpu_layers": -1,
  "n_batch": 512,
  "flash_attn": true,
  "type_k": 8,
  "type_v": 8,
  "completion_max_tokens": 256,
  "temperature": 0.2,
  "uncensored": true,
  "nsfw_allowed": true
}
```

| Key | What it does |
|---|---|
| `n_ctx` | Context window size. Higher = more memory. Start at 4096. |
| `n_gpu_layers` | `-1` = offload all layers to GPU. `0` = CPU only. Try `-1` first. |
| `n_batch` | Batch size. Higher = faster prompt processing. 512 is a good default. |
| `flash_attn` | `true` = faster attention, less VRAM. Always leave this on. |
| `type_k` / `type_v` | `8` = int8 KV cache quantization. Halves KV cache VRAM. Leave at 8. |
| `completion_max_tokens` | Max tokens per reply. 256 is fast. 512–1024 for longer outputs. |
| `temperature` | How creative/random. `0.1` = focused. `0.7` = creative. |
| `uncensored` | `true` = no content filtering. Layla will respond to anything. |

---

## Boss / minion (dual GGUF)

Use a **small fast** model for short chat turns and a **larger** model for coding and reasoning when you have enough RAM (or accept the risk of forcing dual load).

1. Put both `.gguf` files under `models/` (or your configured `models_dir`).
2. In `agent/runtime_config.json`:
   - **`model_filename`** (or **`coding_model`**) — heavy / agent model.
   - **`chat_model`** or **`models.fast`** — fast chat model basename.
   - Optional: **`chat_model_path`** / **`agent_model_path`** — absolute paths to existing files (basename must still resolve under `models_dir` for loading unless you use the same filename there).
   - **`dual_model_threshold_gb`** — minimum **free** system RAM (GB) before dual routing activates (default `24`). Lower it if you know both models fit.
   - **`force_dual_models`** — if `true`, skip the RAM gate (operator accepts possible OOM). Default `false`.
   - **`route_default_to_chat_model`** — if `true`, heuristic class `default` uses the fast chat model when a chat/fast model is configured. Default `false`.

`GET /health` and `GET /platform/models` include a **`model_routing`** object (`routing_enabled`, `dual_models_active`, resolved `chat_basename` / `agent_basename`, etc.) for debugging.

---

## Voice models (optional)

Layla supports voice input/output when these are installed:

**Speech-to-text (faster-whisper):**
```bash
pip install faster-whisper
```
Model auto-downloads. Set `whisper_model` in config: `"base"` (fast) or `"small"` / `"medium"` (better accuracy).

**Text-to-speech:** the shipped default is **pyttsx3** (system voice, permissive MPL-2.0, zero download) — Layla falls back to it automatically.

For higher-quality offline TTS, **kokoro-onnx is opt-in** (it is **not** in the default install because it pulls `phonemizer-fork`, which is **GPLv3+** — incompatible with Layla's license). Install it yourself only if you accept GPLv3:
```bash
pip install kokoro-onnx soundfile
# or, from the Layla source tree: pip install ".[voice-kokoro]"
```
~80 MB download, fully offline, high quality. Set `tts_voice` in config (default: `"af_heart"`).

---

*Recommended source for GGUF files: [bartowski on HuggingFace](https://huggingface.co/bartowski) — consistently reliable quants.*
