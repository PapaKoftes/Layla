"""Bugs the 2026-12-31 backend benchmark measured (D:/Coding/layla-bench/results/FINDINGS.md).

Each test asserts the mapping that was wrong, not just that a call happened:
- /agent refused Ollama-only and LiteLLM-only installs with 503 no_model (readiness only knew llama_server_url).
- inference_backend=litellm sent remote_model_name ("llama3.1") to LiteLLM: "LLM Provider NOT provided" every turn.
- LiteLLM had no way to point a model at a local server, and one short outage locked the only provider out 5 min.
- Ollama failures (its engine crashed with HTTP 500 "CUDA error") reached the operator as an empty reply.
"""
import io
import sys
import urllib.error
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _status_with(monkeypatch, tmp_path, **cfg):
    import runtime_safety
    from services.llm import llm_gateway

    base = {"llama_server_url": "", "inference_backend": "auto", "models_dir": str(tmp_path),
            "model_filename": "absent.gguf", "litellm_enabled": False, "litellm_default_model": None,
            "ollama_base_url": "", "onnx_model_path": "", "model_server_enabled": False}
    base.update(cfg)
    monkeypatch.setattr(runtime_safety, "load_config", lambda: dict(base))
    return llm_gateway.model_loaded_status()


@pytest.mark.parametrize("cfg,backend", [
    ({"ollama_base_url": "http://127.0.0.1:11434"}, "ollama"),
    ({"inference_backend": "litellm", "litellm_default_model": "openai/qwen4"}, "litellm"),
    ({"litellm_enabled": True, "litellm_default_model": "openai/qwen4"}, "litellm"),
])
def test_backends_without_a_local_gguf_are_ready(monkeypatch, tmp_path, cfg, backend):
    st = _status_with(monkeypatch, tmp_path, **cfg)
    assert st.get("error") is None, st
    assert st.get("backend") == backend


def test_in_process_without_a_gguf_still_reports_no_model(monkeypatch, tmp_path):
    """The guard direction: the fix must not make a missing GGUF look ready."""
    st = _status_with(monkeypatch, tmp_path)
    assert st.get("error"), "PROBE BROKEN or regression: missing GGUF reported ready"


def test_litellm_backend_sends_litellm_default_model(monkeypatch):
    from services.llm import inference_router, litellm_gateway

    seen = {}

    def fake(cfg, prompt, max_tokens, temperature, stop, stream, timeout, model_name=None):
        seen["model"] = model_name
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(litellm_gateway, "run_completion_litellm", fake)
    cfg = {"inference_backend": "litellm", "litellm_default_model": "openai/qwen4", "remote_model_name": "llama3.1",
           "model_override_enabled": False}
    inference_router.run_completion("hi", cfg_override=cfg, stop=[])
    assert seen["model"] == "openai/qwen4", seen


def test_open_circuit_reorders_but_never_refuses():
    from services.infrastructure import provider_health as ph
    from services.llm.litellm_gateway import _attempt_order

    ph.reset_all()
    try:
        for _ in range(ph.FAILURE_THRESHOLD):
            ph.record_failure("openai", error="RAM low")
        assert not ph.is_healthy("openai"), "PROBE BROKEN: circuit did not open"
        assert _attempt_order(["openai/qwen4"]) == ["openai/qwen4"], "the only provider must still be tried"
        assert _attempt_order(["openai/qwen4", "anthropic/claude"]) == ["anthropic/claude", "openai/qwen4"]
    finally:
        ph.reset_all()


def test_api_base_goes_to_the_default_model_only():
    from services.llm.litellm_gateway import _call_kwargs

    g = {"api_base": "http://127.0.0.1:8090/v1", "default_model": "openai/qwen4"}
    assert _call_kwargs("openai/qwen4", g)["api_base"] == "http://127.0.0.1:8090/v1"
    assert "api_base" not in _call_kwargs("anthropic/claude", g), "a fallback provider must keep its own server"


def test_ollama_stream_failure_is_shown_not_blank(monkeypatch):
    import threading

    from services.llm import inference_router

    def boom(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 500, "err", {},
                                     io.BytesIO(b'{"error":{"message":"CUDA error: shared object initialization failed"}}'))

    monkeypatch.setattr(inference_router.urllib.request, "urlopen", boom)
    gen = inference_router.run_completion_ollama(
        {"ollama_base_url": "http://127.0.0.1:11434"}, "hi", 8, 0.2, 0.9, 1.1, 40, [], True, 5, threading.Lock(),
        model_name="bench-jinx")
    text = "".join(gen)
    assert "CUDA error" in text and "HTTP 500" in text, text


def test_remote_model_name_has_one_owner_the_per_backend_rule(tmp_path, monkeypatch):
    """runtime_safety defaulted to "llama3.1" and the example config to "layla"; the default always won, so an
    OpenAI-compatible server got "llama3.1" and LAN discovery advertised a model the machine did not have."""
    import importlib
    import json

    (tmp_path / "runtime_config.json").write_text(json.dumps({"inference_backend": "openai_compatible"}), "utf-8")
    monkeypatch.setenv("LAYLA_DATA_DIR", str(tmp_path))
    import runtime_safety

    importlib.reload(runtime_safety)
    try:
        runtime_safety.invalidate_config_cache()
        cfg = runtime_safety.load_config()
        assert cfg.get("inference_backend") == "openai_compatible", "PROBE BROKEN: the tmp config was not loaded"
        assert cfg.get("remote_model_name") == ""
        ex = json.loads((Path(runtime_safety.__file__).parent / "runtime_config.example.json").read_text("utf-8"))
        assert ex["remote_model_name"] == ""
    finally:
        monkeypatch.delenv("LAYLA_DATA_DIR")
        importlib.reload(runtime_safety)
        runtime_safety.invalidate_config_cache()

    from services.llm import inference_router as ir

    seen = {}

    def rec(cfg, prompt, *a, model_name=None, **k):
        seen["model"] = model_name
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(ir, "run_completion_ollama", rec)
    monkeypatch.setattr(ir, "run_completion_openai_compatible", rec)
    for backend, expect in (("ollama", "llama3.1"), ("openai_compatible", "layla")):
        seen.clear()
        cfg = {"inference_backend": backend, "remote_model_name": "", "model_override_enabled": False,
               "llama_server_url": "http://127.0.0.1:9", "ollama_base_url": "http://127.0.0.1:9"}
        ir.run_completion("hi", cfg_override=cfg, stop=[])
        assert seen.get("model") == expect, (backend, seen)
