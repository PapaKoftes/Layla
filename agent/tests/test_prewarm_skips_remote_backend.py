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
    import threading

    import runtime_safety
    import services.llm.llm_gateway as g

    # Count only loads from the thread THIS call starts: a prewarm thread left over from an earlier test (one
    # that started the app) can wake while _get_llm is patched and be counted too (CI 2026-12-15: [1, 1]).
    before = {t.ident for t in threading.enumerate()}
    loads = []
    monkeypatch.setattr(runtime_safety, "load_config", lambda: cfg)
    monkeypatch.setattr(g, "_get_llm", lambda *a, **k: loads.append(threading.get_ident()))
    g.prewarm_llm()
    for t in threading.enumerate():
        if t.name == "llm-prewarm" and t.ident not in before:
            t.join(timeout=10)
    return [1 for i in loads if i not in before]


def test_remote_backend_does_not_load_the_model_in_process(monkeypatch):
    assert not _run(monkeypatch, {"inference_backend": "openai_compatible", "llama_server_url": "http://127.0.0.1:9"})


def test_local_backend_still_prewarms(monkeypatch):
    assert _run(monkeypatch, {"inference_backend": "llama_cpp"}) == [1], "PROBE BROKEN or local prewarm lost"
