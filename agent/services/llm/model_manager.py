"""
Local model manager: list and benchmark installed GGUF models. Downloads go through install/model_downloader
(the catalog); the hardware pick through install/model_selector.
Models stored under ~/.layla/models/ (configurable via runtime_config.models_dir).
"""
from __future__ import annotations

import urllib.request
from pathlib import Path
from typing import Any


def _get_models_dir() -> Path:
    """Models directory. Default ~/.layla/models, overridable via config."""
    try:
        import runtime_safety
        cfg = runtime_safety.load_config()
        raw = cfg.get("models_dir")
        if raw:
            return Path(raw).expanduser().resolve()
    except Exception:
        pass
    from services.infrastructure.data_paths import layla_data_file
    return layla_data_file("models")


def list_models() -> list[dict[str, Any]]:
    """
    List .gguf models in the models directory.
    Returns list of {filename, path, size_mb}.
    """
    models_dir = _get_models_dir()
    models_dir.mkdir(parents=True, exist_ok=True)
    result = []
    for p in sorted(models_dir.glob("*.gguf")):
        try:
            size_mb = round(p.stat().st_size / (1024 * 1024), 1)
        except Exception:
            size_mb = 0.0
        result.append({"filename": p.name, "path": str(p), "size_mb": size_mb})
    return result


def benchmark_model(name: str) -> dict[str, Any]:
    """
    Benchmark a model (tokens/sec, latency).
    Delegates to model_benchmark when available.
    """
    try:
        from services.llm.model_benchmark import run_benchmark
        return run_benchmark(name)
    except ImportError:
        return {"ok": False, "error": "model_benchmark not available", "tokens_per_sec": None}
    except Exception as e:
        return {"ok": False, "error": str(e), "tokens_per_sec": None}
