"""With a remote model server, startup must not load the GGUF in-process as well (a second copy in RAM/VRAM).

Live (2026-12-12, llama_server_url set): the Layla log showed "LLM pre-warm failed: Failed to load model from file
...Qwen4...gguf": the prewarm thread tried to load the model next to the server already serving it.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def _run(monkeypatch, cfg):
    import runtime_safety
    import services.llm.llm_gateway as g

    loads = []
    monkeypatch.setattr(runtime_safety, "load_config", lambda: cfg)
    monkeypatch.setattr(g, "_get_llm", lambda *a, **k: loads.append(1))
    g.prewarm_llm()
    for t in __import__("threading").enumerate():
        if t.name == "llm-prewarm":
            t.join(timeout=10)
    return loads


def test_remote_backend_does_not_load_the_model_in_process(monkeypatch):
    assert not _run(monkeypatch, {"inference_backend": "openai_compatible", "llama_server_url": "http://127.0.0.1:9"})


def test_local_backend_still_prewarms(monkeypatch):
    assert _run(monkeypatch, {"inference_backend": "llama_cpp"}) == [1], "PROBE BROKEN or local prewarm lost"
