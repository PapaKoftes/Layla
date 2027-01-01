# Using Ollama with Layla (optional)

Ollama is an **optional** backend. Layla runs without it: the default is a GGUF loaded in-process, and the
recommended setup is the managed Basalt or llama-server engine (see [MODELS.md](MODELS.md)). Use Ollama if you
already have it and its model library, or if you want one model server shared by several apps.

Measured on an RTX 5060 Ti 16 GB; the first two rows run the same GGUF
([docs/BACKEND_BENCHMARK_2026-12.md](docs/BACKEND_BENCHMARK_2026-12.md)):

| Backend | Agent tasks passed (17) | Generation | Cold start |
|---|---|---|---|
| Ollama, Qwen2.5-Coder-7B Q4_K_M | 88% | 83 tok/s | 4.5 s |
| llama-server (managed), same GGUF | 88% | 75 tok/s | 8.8 s |
| Basalt + Qwen4-35B-A3B (recommended) | 92% | 147 tok/s | 20 s |

Ollama's engine failed to start two larger models on this Blackwell GPU (jinx-20b and Qwen4-35B-A3B, HTTP 500
`CUDA error: shared object initialization failed`). Since 1.7.8 Layla shows that error instead of an empty reply.

## 1. Install Ollama

- **Windows:** download from [ollama.com](https://ollama.com) and install. The installer adds a tray app that
  starts with Windows; remove it from Startup if you only want it while Layla runs.
- To keep models off the system drive, set `OLLAMA_MODELS` (for example `D:\Ollama\models`) before the first pull.

## 2. Get a model

Pull one from the library:

```powershell
ollama pull qwen2.5-coder:7b
```

Or reuse a GGUF you already have, with no second download. Create a file `Modelfile` with one line:

```
FROM C:\path\to\your-model.gguf
```

then run:

```powershell
ollama create my-model -f Modelfile
```

For a split GGUF (`-00001-of-00003.gguf`), point `FROM` at the folder that holds the parts.

## 3. Point Layla at Ollama

In `agent/runtime_config.json`:

```json
"inference_backend": "ollama",
"ollama_base_url": "http://127.0.0.1:11434",
"remote_model_name": "qwen2.5-coder:7b"
```

`remote_model_name` is the Ollama model name (`ollama list` shows them). No GGUF is needed on Layla's side.
Before 1.7.8, `/agent` refused every message with "no model" unless a GGUF was also present.

Restart Layla. The model loads on the first message; Ollama unloads it after 5 idle minutes by default.

## Two different Ollama features

| Feature | What it does | Setting |
|---|---|---|
| Ollama as Layla's **backend** (this page) | Layla sends completions to Ollama | `inference_backend: "ollama"` + `ollama_base_url` |
| Layla **serving an Ollama API** | apps that speak Ollama (Open WebUI and others) talk to Layla | always on, `routers/ollama_compat.py` |
