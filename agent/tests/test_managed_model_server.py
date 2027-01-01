"""Layla starts, adopts, reports and stops its model engine (Basalt / llama-server), and points inference at it.

Before this the operator had to start the engine by hand, correctly (CUDA 13 DLLs, grammar on, thinking off), and
a request sent while it loaded - or a probe cached while it loaded - failed for the whole session.
"""
import json
import socket
import sys
import textwrap
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

_FAKE_ENGINE = textwrap.dedent('''
    import json, sys, time
    from http.server import BaseHTTPRequestHandler, HTTPServer
    port, load_s = int(sys.argv[1]), float(sys.argv[2])
    t0 = time.time()
    class H(BaseHTTPRequestHandler):
        def _send(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers()
            self.wfile.write(b)
        def do_GET(self):
            loaded = time.time() - t0 >= load_s
            if self.path == "/health":
                self._send(200 if loaded else 503, {"loaded": loaded, "progress": min(1, (time.time() - t0) / max(load_s, 1e-6))})
            elif self.path == "/props":
                self._send(200 if loaded else 503, {"build_info": "fake"} if loaded else {})
            else:
                self._send(404, {})
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0); json.loads(self.rfile.read(n))
            if time.time() - t0 < load_s:
                self._send(503, {"error": {"message": "Loading model"}}); return
            self._send(200, {"choices": [{"message": {"content": "engine says hi"}}]})
        def log_message(self, *a): pass
    HTTPServer(("127.0.0.1", port), H).serve_forever()
''')


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def engine(monkeypatch, tmp_path):
    from services.llm import model_server as ms

    script = tmp_path / "fake_engine.py"
    script.write_text(_FAKE_ENGINE, encoding="utf-8")
    port = _free_port()
    cfg = {"model_server_enabled": True, "model_server_port": port, "model_server_start_timeout_seconds": 30,
           "model_server_alias": "qwen4"}
    load_s = {"v": 2.0}
    monkeypatch.setenv("LAYLA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(ms, "build_command",
                        lambda c: ([sys.executable, str(script), str(port), str(load_s["v"])], None, tmp_path))
    ms._state.clear()
    ms._state["status"] = "disabled"
    yield ms, cfg, load_s
    ms.stop()
    ms._state.clear()
    ms._state["status"] = "disabled"


def test_start_waits_for_the_load_then_serves_and_stops(engine):
    ms, cfg, _ = engine
    st = ms.start(cfg)
    assert st["status"] == "starting", f"PROBE BROKEN: {st}"
    assert ms.wait_until_ready(cfg, timeout=30), f"never ready: {ms.status(cfg)}"
    assert ms.status(cfg)["ready_after_s"] >= 1.5, "reported ready before the engine finished loading"
    pid = ms.status(cfg)["pid"]
    ms.stop()
    time.sleep(0.5)
    import psutil

    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE, "engine left running"


def test_a_request_during_the_load_waits_instead_of_failing(engine, monkeypatch):
    import threading

    import services.llm.inference_router as ir

    ms, cfg, _ = engine
    ms.start(cfg)
    full = {**cfg, "llama_server_url": ms.server_url(cfg), "remote_model_name": "qwen4"}
    ir._llama_cpp_server_cache.pop(ms.server_url(cfg), None)
    out = ir.run_completion_openai_compatible(full, "hi", 16, 0.1, 0.9, 1.1, 40, [], False, 30, threading.Lock())
    assert out["choices"][0]["message"]["content"] == "engine says hi", out
    # the llama.cpp probe ran after the load, so the grammar path is on (not cached "no" from a 503)
    assert ir.is_llama_cpp_server(full) is True


def test_a_probe_during_a_load_is_not_remembered(engine):
    """An engine Layla does not manage, probed while it loads, must be probed again later - not marked
    "not llama.cpp" for the session (which silently turned off grammar-constrained decisions)."""
    import subprocess

    import services.llm.inference_router as ir

    ms, cfg, load_s = engine
    load_s["v"] = 3.0
    argv, _, cwd = ms.build_command(cfg)
    outside = subprocess.Popen(argv, cwd=str(cwd))
    plain = {"llama_server_url": ms.server_url(cfg)}  # not managed: no wait
    try:
        ir._llama_cpp_server_cache.pop(ms.server_url(cfg), None)
        for _ in range(50):  # wait until it answers at all (503 while loading)
            try:
                urllib.request.urlopen(ms.server_url(cfg) + "/health", timeout=1)
            except urllib.error.HTTPError:
                break
            except Exception:
                time.sleep(0.1)
        assert ir.is_llama_cpp_server(plain) is False, "PROBE BROKEN: the engine was already loaded"
        for _ in range(60):
            if ms._health(cfg)[0]:
                break
            time.sleep(0.2)
        assert ir.is_llama_cpp_server(plain) is True, "a probe made during the load was cached for the session"
    finally:
        ir._llama_cpp_server_cache.pop(ms.server_url(cfg), None)
        outside.kill()


def test_an_engine_already_running_is_adopted_not_duplicated(engine):
    import subprocess

    ms, cfg, load_s = engine
    load_s["v"] = 0.0
    argv, _, cwd = ms.build_command(cfg)
    outside = subprocess.Popen(argv, cwd=str(cwd))
    try:
        for _ in range(60):
            if ms._health(cfg)[0]:
                break
            time.sleep(0.2)
        assert ms._health(cfg)[0], f"PROBE BROKEN: the outside engine never answered: {ms._health(cfg)}"
        st = ms.start(cfg)
        assert st["status"] == "ready" and st.get("adopted") is True, st
        ms.stop()  # must not kill an engine Layla did not start
        assert outside.poll() is None, "stop() killed an engine Layla only adopted"
    finally:
        outside.kill()


def test_an_engine_that_dies_while_loading_is_reported(engine, monkeypatch, tmp_path):
    ms, cfg, _ = engine
    monkeypatch.setattr(ms, "build_command",
                        lambda c: ([sys.executable, "-c", "import sys; print('CUDA error: no device'); sys.exit(3)"],
                                   None, tmp_path))
    ms.start(cfg)
    assert ms.wait_until_ready(cfg, timeout=15) is False
    st = ms.status(cfg)
    assert st["status"] == "exited" and st["exit_code"] == 3, st
    assert "CUDA error" in st.get("log_tail", ""), f"the log tail does not say why: {st}"


def test_config_points_inference_at_the_managed_engine(monkeypatch, tmp_path):
    import runtime_safety

    conf = tmp_path / "runtime_config.json"
    conf.write_text(json.dumps({"model_server_enabled": True, "model_server_port": 8123,
                                "model_server_alias": "qwen4", "model_server_context": 32768,
                                "llama_server_url": "http://elsewhere:1"}), encoding="utf-8")
    monkeypatch.setattr(runtime_safety, "CONFIG_FILE", conf)
    runtime_safety.invalidate_config_cache()
    try:
        cfg = runtime_safety.load_config()
        assert cfg["llama_server_url"] == "http://127.0.0.1:8123"
        assert cfg["remote_model_name"] == "qwen4" and cfg["n_ctx"] == 32768
        from services.llm.inference_router import effective_inference_backend

        assert effective_inference_backend(cfg) == "openai_compatible"
    finally:
        runtime_safety.invalidate_config_cache()


def test_basalt_command_turns_on_grammars_and_turns_off_thinking(monkeypatch, tmp_path):
    from services.llm import model_server as ms

    root = tmp_path / "basalt"
    (root / "bin").mkdir(parents=True)
    (root / "cuda").mkdir()
    (root / "bin" / ("basalt.exe" if sys.platform == "win32" else "basalt")).write_bytes(b"")
    pack = tmp_path / "Qwen4.basalt"
    pack.write_bytes(b"x")
    monkeypatch.setenv("LAYLA_DATA_DIR", str(tmp_path / "data"))
    # The budget is capped to the RAM free right now; pin it, or this fails whenever the machine is busy.
    import types

    import psutil
    monkeypatch.setattr(psutil, "virtual_memory", lambda: types.SimpleNamespace(available=20 * 2**30))
    argv, env, cwd = ms.build_command({"model_server_engine": "basalt", "model_server_dir": str(root),
                                       "model_server_model": str(pack), "model_server_port": 8090,
                                       "model_server_context": 16384, "model_server_alias": "qwen4"})
    conf = json.loads(Path(argv[argv.index("--config") + 1]).read_text(encoding="utf-8"))
    assert conf["server"]["gbnf-grammar"] == "on" and conf["server"]["health-loading"] == "503"
    m = conf["models"][0]
    assert m["reasoning-effort"] == "none" and m["max-context"] == 16384 and m["alias"] == "qwen4"
    assert m.get("resident-budget-gib") == 4, "no RAM expert budget: Basalt fills RAM to its guard and refuses requests"
    assert env["PATH"].split(";" if sys.platform == "win32" else ":")[0] == str(root / "cuda")
    with pytest.raises(ValueError, match="not a file"):
        ms.build_command({"model_server_engine": "basalt", "model_server_dir": str(root),
                          "model_server_model": str(tmp_path / "missing.basalt")})


def test_start_and_wait_returns_when_ready_not_at_the_timeout(engine):
    """It joined the watcher thread, which keeps running to report crashes: 10 minutes for an engine ready in 8 s."""
    ms, cfg, load_s = engine
    load_s["v"] = 0.5
    t = time.time()
    assert ms.start(cfg, wait=True)["status"] == "ready"
    assert time.time() - t < 15  # the fixture's timeout is 30 s


def test_a_quick_choice_never_waits_for_a_loading_engine(engine):
    from services.llm.gbnf_grammar import run_remote_choice

    ms, cfg, load_s = engine
    load_s["v"] = 5.0
    ms.start(cfg)
    c = {**cfg, "llama_server_url": ms.server_url(cfg)}
    t = time.time()
    assert run_remote_choice(c, "pick", ["a", "b"]) is None
    assert time.time() - t < 2


def test_health_reports_the_engine_as_the_model(engine):
    from fastapi.testclient import TestClient

    import runtime_safety
    from main import app

    ms, cfg, _ = engine
    ms._state.update(status="exited", exit_code=3, error="the model server stopped")
    real = runtime_safety.load_config
    try:
        runtime_safety.load_config = lambda *a, **k: {**real(), **cfg}
        with TestClient(app) as c:
            h = c.get("/health").json()
    finally:
        runtime_safety.load_config = real
    assert h["model_server"]["status"] == "exited" and h["model_loaded"] is False, h.get("model_server")
    assert "Model server exited" in (h.get("model_error") or ""), h.get("model_error")
    assert urllib.request  # (imported for the fake engine's client side)


def test_a_task_route_cannot_name_a_model_the_engine_does_not_serve(monkeypatch):
    """Operator config models.code = "magicoder": with one managed engine, a coding request must still ask for
    the engine's alias, not a model it does not have."""
    import services.llm.inference_router as ir
    from services.llm import model_router

    seen = {}
    monkeypatch.setattr(model_router, "route_model", lambda task, aspect_id=None: "magicoder")
    monkeypatch.setattr(ir, "run_completion_openai_compatible",
                        lambda cfg, *a, model_name=None, **k: seen.update(model=model_name) or {})
    base = {"llama_server_url": "http://127.0.0.1:1", "inference_backend": "openai_compatible",
            "remote_model_name": "qwen4"}
    ir.run_completion("hi", 8, 0.1, stream=False, cfg_override=base, model_override="coding")
    assert seen.pop("model") == "magicoder", "PROBE BROKEN: the route is not applied without a managed engine"
    ir.run_completion("hi", 8, 0.1, stream=False, cfg_override={**base, "model_server_enabled": True},
                      model_override="coding")
    assert seen["model"] == "qwen4", f"a routed request named {seen['model']!r}, which the engine does not serve"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object")
def test_killing_layla_outright_also_ends_the_engine_tree(tmp_path):
    """Closing the START.bat window ends Python without shutdown hooks. The engine (and its own children - Basalt is
    a chain of four processes) must not survive holding the GPU."""
    import subprocess

    import psutil

    pidfile = tmp_path / "grandchild.pid"
    engine = tmp_path / "engine.py"
    engine.write_text(textwrap.dedent(f'''
        import subprocess, sys, time
        g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        open(r"{pidfile}", "w").write(str(g.pid))
        time.sleep(120)
    '''), encoding="utf-8")
    layla = tmp_path / "layla.py"
    layla.write_text(textwrap.dedent(f'''
        import sys, time
        sys.path.insert(0, r"{AGENT_DIR}")
        from services.llm import model_server as ms
        ms.build_command = lambda c: ([sys.executable, r"{engine}"], None, r"{tmp_path}")
        ms._health = lambda c, timeout=3.0: (False, {{}})
        ms.start({{"model_server_enabled": True, "model_server_port": 1, "model_server_start_timeout_seconds": 120}})
        time.sleep(120)
    '''), encoding="utf-8")
    import os

    env = dict(os.environ, LAYLA_DATA_DIR=str(tmp_path / "data"))
    parent = subprocess.Popen([sys.executable, str(layla)], env=env)
    try:
        for _ in range(100):
            if pidfile.exists() and pidfile.read_text().strip():
                break
            time.sleep(0.2)
        assert pidfile.exists(), "PROBE BROKEN: the fake engine never started its child"
        grandchild = int(pidfile.read_text())
        assert psutil.pid_exists(grandchild), "PROBE BROKEN: grandchild not running"
        subprocess.run(["taskkill", "/F", "/PID", str(parent.pid)], capture_output=True)  # NOT the tree: just Layla
        deadline = time.time() + 10
        while time.time() < deadline and psutil.pid_exists(grandchild):
            time.sleep(0.2)
        assert not psutil.pid_exists(grandchild), "the engine's process tree outlived Layla"
    finally:
        parent.kill()
        if pidfile.exists():
            try:
                psutil.Process(int(pidfile.read_text())).kill()
            except Exception:
                pass


def test_llama_server_sizes_the_gpu_share_itself(tmp_path):
    """-ngl 999 forced a 33 GB MoE onto a 16 GB card (7 tok/s); llama-server's default fits it and spills experts."""
    from services.llm import model_server as ms

    root = tmp_path / "llama"
    root.mkdir()
    (root / ("llama-server.exe" if sys.platform == "win32" else "llama-server")).write_bytes(b"")
    gguf = tmp_path / "m.gguf"
    gguf.write_bytes(b"x")
    argv, _, _ = ms.build_command({"model_server_engine": "llama_server", "model_server_dir": str(root),
                                   "model_server_model": str(gguf), "model_server_port": 8091,
                                   "model_server_context": 8192, "model_server_alias": "q"})
    assert "-m" in argv and argv[argv.index("-m") + 1] == str(gguf.resolve()), f"PROBE BROKEN: {argv}"
    assert not {"-ngl", "--n-gpu-layers", "--gpu-layers"} & set(argv), argv
    assert "--jinja" in argv


def _llama_root(tmp_path, name="llama"):
    root = tmp_path / name
    root.mkdir()
    (root / ("llama-server.exe" if sys.platform == "win32" else "llama-server")).write_bytes(b"")
    gguf = tmp_path / f"{name}.gguf"
    gguf.write_bytes(b"x")
    return {"model_server_engine": "llama_server", "model_server_dir": str(root), "model_server_model": str(gguf),
            "model_server_port": 8091, "model_server_context": 8192, "model_server_alias": "q"}


@pytest.mark.parametrize("help_text,expected", [
    # b13132's own --help line for the flag
    ("--reasoning-budget N                    token budget for thinking: -1 for unrestricted, 0 for immediate end",
     True),
    # an older build: --reasoning exists, --reasoning-budget does not (passing it would stop the engine starting)
    ("-rea,  --reasoning [on|off|auto]        Use reasoning/thinking in the chat\n"
     "--reasoning-budget-message MESSAGE      message injected", False),
])
def test_llama_server_budget_zero_only_when_the_binary_lists_it(tmp_path, monkeypatch, help_text, expected):
    """gpt-oss / jinx ignore --reasoning off and think hidden before every reply (3.55 s -> 0.69 s TTFT with a 0
    budget). The flag is passed only when this llama-server's --help lists it: older builds refuse unknown flags."""
    import subprocess as sp

    from services.llm import model_server as ms

    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return sp.CompletedProcess(cmd, 0, stdout=help_text, stderr="")

    monkeypatch.setattr(ms.subprocess, "run", fake_run)
    argv, _, _ = ms.build_command(_llama_root(tmp_path))
    assert calls and calls[0][-1] == "--help", f"PROBE BROKEN: --help was not asked: {calls}"
    assert argv[argv.index("--reasoning") + 1] == "off", argv
    if expected:
        assert argv[argv.index("--reasoning-budget") + 1] == "0", argv
    else:
        assert "--reasoning-budget" not in argv, argv


def test_llama_server_help_that_cannot_run_means_no_budget_flag(tmp_path):
    """An exe whose --help fails (here: not a real binary) still gets a command, just without the new flag."""
    from services.llm import model_server as ms

    argv, _, _ = ms.build_command(_llama_root(tmp_path, "broken"))
    assert "--jinja" in argv and "--reasoning-budget" not in argv, argv
