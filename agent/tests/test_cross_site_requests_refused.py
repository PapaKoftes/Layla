"""Another website must not be able to drive Layla through the operator's browser."""
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import runtime_safety
from services.safety.origin_guard import cross_site_reason, outside_peer_reason

HOST = "localhost:8000"
EVIL = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}


@pytest.fixture()
def client(monkeypatch, tmp_path):
    cfg = tmp_path / "runtime_config.json"
    cfg.write_text(json.dumps({"safe_mode": True}), encoding="utf-8")
    monkeypatch.setattr(runtime_safety, "CONFIG_FILE", cfg)
    runtime_safety.invalidate_config_cache()
    from main import app

    c = TestClient(app, client=("127.0.0.1", 5555), base_url=f"http://{HOST}")
    c.on_disk = lambda: json.loads(cfg.read_text(encoding="utf-8"))
    yield c
    runtime_safety.invalidate_config_cache()


@pytest.mark.parametrize("headers", [
    EVIL,
    {"Origin": "https://evil.example"},          # a browser without Sec-Fetch-*
    {"Origin": "null"},                          # a sandboxed frame
    {"Origin": "http://localhost:3000"},         # another program's page on this computer
    {"Sec-Fetch-Site": "cross-site"},
])
def test_a_website_cannot_switch_off_approvals(client, headers):
    body = json.dumps({"safe_mode": False, "tool_approval_bypass": True})
    r = client.post("/settings", content=body, headers={**headers, "Content-Type": "text/plain"})
    assert r.status_code == 403 and r.json()["error"] == "cross_site_request"
    assert client.on_disk() == {"safe_mode": True}


@pytest.mark.parametrize("headers", [
    {"Origin": f"http://{HOST}", "Sec-Fetch-Site": "same-origin"},   # Layla's own page
    {},                                                              # a program
])
def test_layla_and_programs_still_can(client, headers):
    assert client.post("/settings", json={"safe_mode": False}, headers=headers).status_code == 200
    assert client.on_disk()["safe_mode"] is False


def test_another_device_is_refused_until_remote_access_is_on(client, monkeypatch):
    from main import app
    lan = TestClient(app, client=("192.168.1.50", 5555), base_url=f"http://{HOST}")  # a faked Host: localhost
    r = lan.post("/settings", json={"safe_mode": False})
    assert r.status_code == 403 and r.json()["error"] == "remote_access_off" and client.on_disk() == {"safe_mode": True}
    with pytest.raises(WebSocketDisconnect), lan.websocket_connect("/ws"):
        pass
    monkeypatch.setenv("LAYLA_IN_CONTAINER", "1")
    assert lan.get("/version").status_code == 200
    monkeypatch.delenv("LAYLA_IN_CONTAINER")
    assert outside_peer_reason("192.168.1.50", {"remote_enabled": True}) == ""  # the login takes over


def test_a_website_cannot_open_the_socket(client):
    with pytest.raises(WebSocketDisconnect) as e, client.websocket_connect("/ws", headers={"Origin": "https://evil.example"}):
        pass
    assert e.value.code == 4003
    with client.websocket_connect("/ws", headers={"Origin": f"http://{HOST}", "Host": HOST}) as ws:
        assert ws.receive_json()


@pytest.mark.parametrize("method,path,headers,refused", [
    ("GET", "/setup/download", {"sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors"}, True),    # <img src>
    ("GET", "/setup/download", {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}, True),   # a link
    ("GET", "/ui/", {"sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate"}, False),             # a link to Layla
    ("GET", "/ui/", {"sec-fetch-site": "none", "sec-fetch-mode": "navigate"}, False),                   # typed address
    ("POST", "/agent", {"origin": "https://layla.my.ts.net", "host": "layla.my.ts.net"}, False),        # TLS tunnel
    ("POST", "/agent", {"origin": "https://localhost.evil.example", "host": HOST}, True),
    ("POST", "/agent", {"origin": "http://127.0.0.1:8000", "host": "127.0.0.1:8000"}, False),
    ("POST", "/agent", {"origin": "http://[::1]:8000", "host": "[::1]:8000"}, False),
    ("POST", "/agent", {"origin": "http://localhost:bad", "host": HOST}, True),
    ("POST", "/agent", {**{k.lower(): v for k, v in EVIL.items()}, "authorization": "Bearer t"}, False),  # needs a preflight
])
def test_what_counts_as_cross_site(method, path, headers, refused):
    assert bool(cross_site_reason(method, path, headers)) is refused


def test_an_origin_the_operator_named_is_allowed_but_a_wildcard_is_not():
    h = {"origin": "https://app.example", "sec-fetch-site": "cross-site", "host": HOST}
    assert cross_site_reason("POST", "/agent", h, {"remote_cors_origins": ["https://app.example"]}) == ""
    assert cross_site_reason("POST", "/agent", h, {"remote_cors_origins": ["*"]})
