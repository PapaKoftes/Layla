"""When the model server refuses a request, the operator sees ITS reason - streamed or not.

Live on Basalt: 147 requests in a row failed with "RAM low ... request stopped" and Layla showed only
"Request failed: HTTP Error 500: Internal Server Error. Is the model server running?" (the server was running; the
reason that says what to do was dropped). A failed STREAM yielded "" - a blank reply with no error at all.
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

REASON = "RAM low (1225 MiB free < 2048 MiB guard): request stopped"


class _Refuse(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps({"error": {"message": REASON, "type": "server_error"}}).encode()
        self.send_response(500)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def log_message(self, *a):
        pass


def _server():
    srv = HTTPServer(("127.0.0.1", 0), _Refuse)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_the_servers_reason_reaches_the_operator():
    import services.llm.inference_router as ir

    srv, url = _server()
    try:
        cfg = {"llama_server_url": url, "remote_model_name": "m"}
        out = ir.run_completion_openai_compatible(cfg, "hi", 8, 0.1, 0.9, 1.1, 40, [], False, 10, threading.Lock())
        text = out["choices"][0]["message"]["content"]
        assert REASON in text and "500" in text, text
        streamed = "".join(ir.run_completion_openai_compatible(cfg, "hi", 8, 0.1, 0.9, 1.1, 40, [], True, 10,
                                                                threading.Lock()))
        assert REASON in streamed, f"a failed stream showed {streamed!r}"
    finally:
        srv.shutdown()
