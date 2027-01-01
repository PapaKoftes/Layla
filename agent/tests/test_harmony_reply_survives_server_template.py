"""A gpt-oss / jinx reply through llama-server is not cut at harmony's "<|end|>" (analysis -> final).

Live (b13132, jinx-20b, v1's real reply request): the server renders the template, so the model writes
"<|channel|>analysis<|message|>...<|end|>" before its answer. With "<|end|>" in the stop list every reply ended
there: reasoning-only (content "") without --reasoning-budget 0, and 4 tokens of raw header with it.
"""
import io
import json
import threading

from services.llm import inference_router as ir
from services.llm.llm_gateway import get_stop_sequences


def _capture(monkeypatch):
    sent = []

    class _Resp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        sent.append(json.loads(req.data.decode("utf-8")))
        return _Resp(json.dumps({"choices": [{"message": {"content": "Hi!"}}]}).encode())

    monkeypatch.setattr(ir.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(ir, "is_llama_cpp_server", lambda cfg, url=None: True)
    return sent


def test_remote_chat_request_drops_the_mid_turn_end_token(monkeypatch):
    sent = _capture(monkeypatch)
    stops = get_stop_sequences()
    assert "<|end|>" in stops and "<|return|>" in stops, "PROBE BROKEN: the in-process stop list changed"
    out = ir.run_completion_openai_compatible({"llama_server_url": "http://127.0.0.1:8090"}, "say hi", 64, 0.2,
                                              0.95, 1.1, 40, stops, False, 30, threading.Lock())
    assert len(sent) == 1, f"PROBE BROKEN: {len(sent)} requests sent"
    body_stop = sent[0]["stop"]
    assert "<|end|>" not in body_stop, "harmony's analysis end would stop the reply before the answer"
    assert "<|return|>" in body_stop and "\nUser:" in body_stop, "the other stops must still be sent"
    assert out["choices"][0]["message"]["content"] == "Hi!"


def test_in_process_stop_list_still_ends_on_harmony_end():
    """The raw in-process prompt already ends inside the final channel: there "<|end|>" IS the end of the answer."""
    assert "<|end|>" in get_stop_sequences()
