"""A llama.cpp server whose chat endpoint rejects grammar output still gets constrained tool decisions.

Live (2026-12-31, jinx-20b / gpt-oss on llama-server b13132 --jinja): every decision came back "HTTP 500: The model
produced output that does not match the expected peg-native format", so no tool ran and the model answered from
nothing ("The configuration file is config.json"). The server can still render the prompt with the model's template
(/apply-template) and complete it under the grammar (/completion), which is what a hand test on that server returned
a correct search_memories decision from.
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

DECISION = '{"action":"tool","tool":"search_memories","args":{"query":"preferred editor"},"priority_level":"high"}'
PEG_500 = b'{"error":{"code":500,"message":"The model produced output that does not match the expected peg-native format"}}'


class _Server:
    """GET /props like llama.cpp; POST routed by path. ``chat_rejects`` mimics the gpt-oss chat parser."""

    def __init__(self, chat_rejects: bool, has_raw_endpoints: bool = True):
        self.paths: list[str] = []
        self.bodies: dict[str, dict] = {}
        srv = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code: int, body: bytes):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self._send(200, json.dumps({"default_generation_settings": {}, "build_info": "b13132"}).encode())

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                srv.paths.append(self.path)
                srv.bodies[self.path] = req
                if self.path == "/v1/chat/completions":
                    if chat_rejects:
                        return self._send(500, PEG_500)
                    return self._send(200, json.dumps({"choices": [{"message": {"content": DECISION}}]}).encode())
                if not has_raw_endpoints:
                    return self._send(404, b'{"error":"not found"}')
                if self.path == "/apply-template":
                    msg = req["messages"][0]["content"]
                    return self._send(200, json.dumps({"prompt": f"<|start|>user<|message|>{msg}<|end|><|start|>assistant"}).encode())
                if self.path == "/completion":
                    return self._send(200, json.dumps({"content": DECISION}).encode())
                return self._send(404, b"{}")

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def fresh():
    import services.llm.gbnf_grammar as g
    import services.llm.inference_router as ir

    ir._llama_cpp_server_cache.clear()
    g._raw_completion_servers.clear()
    g._grammar_refused.clear()
    yield g
    ir._llama_cpp_server_cache.clear()
    g._raw_completion_servers.clear()


def _decide(g, url):
    return g.run_remote_gbnf_agent_decision({"llama_server_url": url}, "Search your saved memory for my editor.",
                                            max_tokens=200, temperature=0.1,
                                            valid_tools=frozenset({"search_memories", "read_file", "reason"}),
                                            force_tool="search_memories")


def test_a_chat_parser_that_rejects_grammar_output_still_gets_the_tool_decision(fresh):
    s = _Server(chat_rejects=True)
    try:
        out = _decide(fresh, s.url)
        assert s.paths[:1] == ["/v1/chat/completions"], f"PROBE BROKEN: chat was not tried first: {s.paths}"
        assert out and out.get("tool") == "search_memories", (out, s.paths)
        # the grammar went to the raw completion, over the server's own rendering of the same message
        assert s.bodies["/completion"]["grammar"] == fresh.build_forced_tool_grammar("search_memories")
        assert "Search your saved memory" in s.bodies["/apply-template"]["messages"][0]["content"]
        assert s.bodies["/completion"]["prompt"].endswith("<|start|>assistant")
        # remembered: the next decision skips the chat endpoint that always fails
        n = len(s.paths)
        assert _decide(fresh, s.url)
        assert "/v1/chat/completions" not in s.paths[n:], s.paths[n:]
    finally:
        s.close()


def test_a_server_whose_chat_endpoint_works_keeps_using_it(fresh):
    s = _Server(chat_rejects=False)
    try:
        assert (_decide(fresh, s.url) or {}).get("tool") == "search_memories"
        assert s.paths == ["/v1/chat/completions"], s.paths   # Qwen / Basalt: unchanged, one request
    finally:
        s.close()


def test_without_the_raw_endpoints_it_falls_back_as_before(fresh):
    s = _Server(chat_rejects=True, has_raw_endpoints=False)
    try:
        assert _decide(fresh, s.url) is None   # the caller's unconstrained chain takes over, as before
        assert s.url not in fresh._raw_completion_servers
    finally:
        s.close()


def test_remote_choice_takes_the_same_route(fresh):
    s = _Server(chat_rejects=True)
    try:
        fresh._raw_completion_servers.add(s.url)
        # the fake answers DECISION to /completion; the point is which endpoint got the choice grammar
        fresh.run_remote_choice({"llama_server_url": s.url}, "pick", ["a", "b"])
        assert "/completion" in s.paths and "/v1/chat/completions" not in s.paths, s.paths
    finally:
        s.close()
