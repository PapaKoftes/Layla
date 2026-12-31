"""The llama.cpp-server path gets the same constrained decisions as in-process, and thinking models are not silent.

Live (2026-12-10, Qwen4-35B-A3B and jinx-20b on llama-server b13132):
- decisions ran unconstrained (GBNF and the forced first tool were local-only), so "Create a file named w.txt ..."
  was answered "Want me to write it?" and nothing was written;
- a thinking model spent the 80-token decision budget on reasoning_content, content came back "", and the
  operator saw a canned "Ready. What do you need?".
A server that is not llama.cpp must never receive llama.cpp-only fields (a real OpenAI API rejects them).
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


class _Fake:
    def __init__(self, llama: bool, reply: dict, stream_chunks: list | None = None, refuse_grammar: bool = False,
                 max_stops: int | None = None):
        self.llama, self.reply, self.stream_chunks, self.requests = llama, reply, stream_chunks, []
        self.refuse_grammar, self.max_stops = refuse_grammar, max_stops
        fake = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                # a non-llama server that still answers 200: detection must check llama.cpp's keys, not the status
                body = json.dumps({"default_generation_settings": {}, "build_info": "b13132"} if fake.llama
                                  else {"object": "list", "data": []}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                fake.requests.append(req)
                if fake.refuse_grammar and "grammar" in req:  # Basalt without --gbnf-grammar on
                    body = b'{"error":{"message":"grammar, grammar_schema: start the server with --gbnf-grammar on"}}'
                    self.send_response(400)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if fake.max_stops is not None and len(req.get("stop") or []) > fake.max_stops:  # Basalt / OpenAI
                    body = json.dumps({"error": {"message": f"stop takes at most {fake.max_stops} strings"}}).encode()
                    self.send_response(400)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if req.get("stream") and fake.stream_chunks is not None:
                    data = "".join(f"data: {json.dumps(c)}\n\n" for c in fake.stream_chunks) + "data: [DONE]\n\n"
                    body = data.encode()
                else:
                    body = json.dumps(fake.reply).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


def _msg(content="", reasoning=None):
    m = {"role": "assistant", "content": content}
    if reasoning is not None:
        m["reasoning_content"] = reasoning
    return {"choices": [{"message": m}]}


@pytest.fixture
def router():
    import services.llm.inference_router as ir

    ir._llama_cpp_server_cache.clear()
    yield ir
    ir._llama_cpp_server_cache.clear()


def _call(ir, cfg, **kw):
    import threading as _t

    return ir.run_completion_openai_compatible(cfg, "hi", 64, 0.1, 0.95, 1.1, 40, [], kw.pop("stream", False), 10,
                                               _t.Lock(), **kw)


def test_llama_cpp_only_fields_go_only_to_llama_cpp(router):
    llama, other = _Fake(True, _msg("ok")), _Fake(False, _msg("ok"))
    try:
        _call(router, {"llama_server_url": llama.url}, extra_body=None)
        _call(router, {"llama_server_url": other.url})
        assert llama.requests[-1].get("chat_template_kwargs") == {"enable_thinking": False}
        assert "chat_template_kwargs" not in other.requests[-1] and "grammar" not in other.requests[-1]
        _call(router, {"llama_server_url": llama.url, "remote_disable_thinking": False})
        assert "chat_template_kwargs" not in llama.requests[-1], "the operator's opt-out is ignored"
    finally:
        llama.close()
        other.close()


def test_a_reasoning_only_reply_is_explained_not_silent(router):
    s = _Fake(True, _msg("", reasoning="Okay, the user is asking..."),
              stream_chunks=[{"choices": [{"delta": {"reasoning_content": "Okay, the user"}}]}])
    try:
        out = _call(router, {"llama_server_url": s.url})
        assert out["choices"][0]["message"]["content"] == router.REASONING_ONLY_NOTE
        streamed = "".join(_call(router, {"llama_server_url": s.url}, stream=True))
        assert streamed == router.REASONING_ONLY_NOTE
    finally:
        s.close()
    ok = _Fake(True, _msg("A real answer.", reasoning="brief"))
    try:
        assert _call(router, {"llama_server_url": ok.url})["choices"][0]["message"]["content"] == "A real answer."
    finally:
        ok.close()


def test_remote_decision_is_grammar_constrained_and_forced(router):
    from services.llm.gbnf_grammar import build_forced_tool_grammar, run_remote_gbnf_agent_decision

    d = '{"action":"tool","tool":"write_file","args":{"path":"w.txt","content":"W-1"},"priority_level":"high"}'
    s = _Fake(True, _msg(d))
    try:
        cfg = {"llama_server_url": s.url}
        out = run_remote_gbnf_agent_decision(cfg, "Create a file named w.txt containing W-1.", max_tokens=768,
                                             temperature=0.1, valid_tools=frozenset({"write_file", "read_file", "reason"}),
                                             force_tool="write_file")
        assert out and out.get("tool") == "write_file" and (out.get("args") or {}).get("content") == "W-1"
        assert s.requests[-1]["grammar"] == build_forced_tool_grammar("write_file")
    finally:
        s.close()
    other = _Fake(False, _msg(d))
    try:
        assert run_remote_gbnf_agent_decision({"llama_server_url": other.url}, "x", max_tokens=80, temperature=0.1,
                                              valid_tools=frozenset({"write_file"})) is None
        assert not other.requests, "a non-llama.cpp server was sent a grammar request"
    finally:
        other.close()


def test_llm_decision_uses_the_remote_constrained_path():
    import ast

    src = (AGENT_DIR / "services" / "agent" / "llm_decision.py").read_text(encoding="utf-8")
    calls = [n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)
             and getattr(n.func, "id", None) == "run_remote_gbnf_agent_decision"]
    assert calls, "llm_decision never calls the remote constrained decision"
    assert any(k.arg == "force_tool" for k in calls[0].keywords), "remote decision is not given the forced tool"


def test_a_server_that_refuses_grammars_is_asked_once(router):
    import services.llm.gbnf_grammar as g

    s = _Fake(True, _msg("{}"), refuse_grammar=True)
    try:
        g._grammar_refused.discard(s.url)
        kw = dict(max_tokens=80, temperature=0.1, valid_tools=frozenset({"read_file"}))
        assert g.run_remote_gbnf_agent_decision({"llama_server_url": s.url}, "x", **kw) is None
        assert len(s.requests) == 1, "PROBE BROKEN: the grammar request was not sent"
        assert g.run_remote_gbnf_agent_decision({"llama_server_url": s.url}, "x", **kw) is None
        assert len(s.requests) == 1, "a server that refused grammars is sent one on every decision"
    finally:
        g._grammar_refused.discard(s.url)
        s.close()


def test_a_server_that_caps_stop_strings_still_answers(router):
    """Live 2026-12-15, Basalt v0.7.3: "stop takes at most 4 strings" -> every streamed answer was a 400 and the
    operator saw "Sorry - I couldn't generate a response". Layla sends ~27 anti-echo stops."""
    import threading as _t

    from services.llm.llm_gateway import get_stop_sequences

    stops = get_stop_sequences()
    assert len(stops) > 4, "PROBE BROKEN: the stop list is not over the cap, so this proves nothing"
    s = _Fake(True, _msg("ok"), stream_chunks=[{"choices": [{"delta": {"content": "Hello there."}}]}], max_stops=4)
    try:
        router._stop_cap.pop(s.url, None)
        streamed = "".join(router.run_completion_openai_compatible(
            {"llama_server_url": s.url}, "hi", 64, 0.1, 0.95, 1.1, 40, stops, True, 10, _t.Lock()))
        assert streamed == "Hello there.", f"a stop-capped server gave no answer: {streamed!r}"
        n = len(s.requests)
        out = router.run_completion_openai_compatible(
            {"llama_server_url": s.url}, "hi", 64, 0.1, 0.95, 1.1, 40, stops, False, 10, _t.Lock())
        assert out["choices"][0]["message"]["content"] == "ok"
        assert len(s.requests) == n + 1, "the stop cap is not remembered: every call pays a rejected request"
        assert s.requests[-1]["stop"] == stops[:4]
    finally:
        router._stop_cap.pop(s.url, None)
        s.close()
