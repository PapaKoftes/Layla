import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.endpoint

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))

from main import app  # noqa: E402


def test_health_fast_shape():
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code in (200, 503)
    payload = r.json()
    assert "status" in payload
    assert "db_ok" in payload
    assert "uptime_seconds" in payload
    assert "knowledge_index_ready" in payload
    assert "knowledge_index_status" in payload
    assert payload["knowledge_index_ready"] is None or isinstance(payload["knowledge_index_ready"], bool)
    assert payload["knowledge_index_status"] is None or isinstance(payload["knowledge_index_status"], str)
    assert "effective_limits" in payload
    el = payload["effective_limits"]
    assert isinstance(el, dict)
    assert "max_tool_calls" in el
    assert "max_runtime_seconds" in el
    assert "response_cache_stats" in payload
    rs = payload["response_cache_stats"]
    assert isinstance(rs, dict)
    assert "hits" in rs and "misses" in rs
    assert "active_model" in payload
    assert isinstance(payload.get("active_model"), str)
    assert "effective_config" in payload
    ec = payload["effective_config"]
    assert isinstance(ec, dict)
    assert "effective_caps" in ec
    assert "features_enabled" in payload
    fe = payload["features_enabled"]
    assert isinstance(fe, dict)
    assert "chroma" in fe and isinstance(fe["chroma"], bool)
    assert "dependencies" in payload
    dep = payload["dependencies"]
    assert isinstance(dep, dict)
    for key in ("llama_cpp", "chroma", "voice_stt", "voice_tts", "tree_sitter"):
        assert key in dep
        assert dep[key] in ("ok", "missing", "error", "none", "unknown")


def test_model_load_failure_is_reported():
    """BL-131: /health must REPORT model-load failure for diagnosis. `status` stays the
    infra-health contract (DB); model readiness is surfaced separately via model_error /
    model_health_warning so a caller can distinguish "service up" from "can't answer yet"."""
    client = TestClient(app)
    payload = client.get("/health").json()
    # When no model is servable, the failure is explicitly surfaced (not swallowed).
    if not payload.get("model_loaded"):
        assert ("model_health_warning" in payload) or payload.get("model_error")
    # And the infra-health status contract is preserved (ok/degraded, not model-driven).
    assert payload.get("status") in ("ok", "degraded")


def test_health_deep_param():
    client = TestClient(app)
    r = client.get("/health?deep=true")
    assert r.status_code in (200, 503)
    payload = r.json()
    assert "chroma_ok" in payload


def test_health_deps_route():
    client = TestClient(app)
    r = client.get("/health/deps")
    assert r.status_code == 200
    data = r.json()
    assert "dependencies" in data
    dep = data["dependencies"]
    assert isinstance(dep, dict)
    assert "llama_cpp" in dep


def test_setup_download_rejects_invalid_filename():
    """Filename must not contain NUL or control chars (path / trust boundary)."""
    client = TestClient(app)
    r = client.get(
        "/setup/download",
        params={"url": "https://example.com/files/x.gguf", "filename": "bad\x00x.gguf"},
    )
    assert r.status_code == 200
    assert "Invalid filename" in r.text or '"error"' in r.text


@pytest.mark.parametrize("extra, name, present", [
    ({"model_server_enabled": True, "llama_server_url": "http://127.0.0.1:8090"}, "Qwen4.basalt", True),
    ({"model_server_enabled": False, "llama_server_url": "http://10.0.0.2:8080", "remote_model_name": "qwen"}, "qwen", None),
    ({"model_server_enabled": False, "llama_server_url": None}, "idle.gguf", False),
])
def test_health_names_the_model_that_answers(monkeypatch, tmp_path, extra, name, present):
    """The header named the unused GGUF while the managed server's model did the answering."""
    import runtime_safety

    pack = tmp_path / "Qwen4.basalt"
    pack.write_bytes(b"x")
    cfg = {**runtime_safety.load_config(), "model_filename": "idle.gguf", "models_dir": str(tmp_path),
           "model_server_model": str(pack), **extra}
    monkeypatch.setattr(runtime_safety, "load_config", lambda: dict(cfg))
    d = TestClient(app).get("/health?deep=true").json()
    assert (d["active_model"], d["model_present"]) == (name, present)


@pytest.mark.parametrize("on_disk", [True, False])
def test_setup_is_ready_with_only_a_model_server(monkeypatch, tmp_path, on_disk):
    """No GGUF is needed then; the first-run screen said "No model found" on a working install."""
    import json

    import runtime_safety

    pack = tmp_path / "Qwen4.basalt"
    if on_disk:
        pack.write_bytes(b"x")
    conf = tmp_path / "runtime_config.json"
    conf.write_text(json.dumps({"model_server_enabled": True, "model_server_model": str(pack),
                                "models_dir": str(tmp_path)}), encoding="utf-8")
    monkeypatch.setattr(runtime_safety, "CONFIG_FILE", conf)
    d = TestClient(app).get("/setup_status").json()
    assert (d["ready"], d["model_valid"], d["resolved_model"]) == (on_disk, on_disk, "Qwen4.basalt")
