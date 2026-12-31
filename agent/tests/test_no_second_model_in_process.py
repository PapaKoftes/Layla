"""While a model server answers, nothing loads the local GGUF inside Layla's process.

Live (2026-12-15, Basalt serving Qwen4): "Benchmark this machine's hardware" made benchmark_hardware(measure_speed)
call _get_llm(), which loaded jinx-20b in-process. The GPU was full, so it took ~8 GB of RAM, starving Basalt
until it refused every request ("RAM critical ... request stopped"). The executor's timeout did not stop the load.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

import pytest

REMOTE = {"inference_backend": "openai_compatible", "llama_server_url": "http://127.0.0.1:8090",
          "remote_model_name": "qwen4", "model_filename": "jinx-20b.gguf"}


def _remote(monkeypatch):
    import runtime_safety
    from services.llm.inference_router import inference_backend_uses_local_gguf

    real = runtime_safety.load_config()
    monkeypatch.setattr(runtime_safety, "load_config", lambda *a, **k: {**real, **REMOTE})
    assert not inference_backend_uses_local_gguf(runtime_safety.load_config()), "PROBE BROKEN: config is not remote"


def test_get_llm_refuses_while_a_model_server_answers(monkeypatch):
    _remote(monkeypatch)
    import llama_cpp

    loaded = []
    monkeypatch.setattr(llama_cpp, "Llama", lambda *a, **k: loaded.append(k) or object())
    from services.llm.llm_gateway import _get_llm

    with pytest.raises(RuntimeError, match="model server"):
        _get_llm()
    assert not loaded, "a local model was constructed beside the model server"


def test_hardware_benchmark_times_the_engine_that_answers(monkeypatch):
    _remote(monkeypatch)
    import services.llm.llm_gateway as gw
    import services.llm.model_manager as mm

    monkeypatch.setattr(mm, "benchmark_model", lambda *a, **k: pytest.fail("benchmarked the local GGUF"))
    monkeypatch.setattr(gw, "run_completion", lambda *a, **k: {
        "choices": [{"message": {"content": "1 2 3 4 5"}}], "usage": {"completion_tokens": 40}})
    from layla.tools.impl.system import benchmark_hardware

    sp = benchmark_hardware(measure_speed=True)["speed"]
    assert sp["ok"] and sp["backend"] == "model_server" and sp["completion_tokens"] == 40, sp
