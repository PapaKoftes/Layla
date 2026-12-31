"""Tests for transports/base inbound gate (no Layla server)."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Ensure we import the repo-level transports.base, not a stale cached module
for _k in [k for k in sys.modules if k == "transports" or k.startswith("transports.")]:
    del sys.modules[_k]
from transports import base as tb  # noqa: E402


@pytest.fixture
def isolated_repo_root(tmp_path, monkeypatch):
    monkeypatch.setattr(tb, "_REPO_ROOT", tmp_path)
    return tmp_path


def test_parse_id_list():
    assert tb._parse_id_list("") == set()
    assert tb._parse_id_list("a, b  c") == {"a", "b", "c"}


def test_allowlist_allows_matching_id(isolated_repo_root, monkeypatch):
    monkeypatch.setattr(
        tb,
        "get_inbound_transport_security",
        lambda: {
            "allowlist": {"99", "telegram:100"},
            "pairing_secret": "",
            "open_to_anyone": False,
        },
    )
    assert tb.check_transport_inbound("telegram", "99", "hi")[0] is True
    assert tb.check_transport_inbound("telegram", "100", "hi")[0] is True
    assert tb.check_transport_inbound("telegram", "101", "hi")[0] is False


def test_pairing_then_chat(isolated_repo_root, monkeypatch):
    monkeypatch.setattr(
        tb,
        "get_inbound_transport_security",
        lambda: {
            "allowlist": set(),
            "pairing_secret": "sekret",
            "open_to_anyone": False,
        },
    )
    ok, msg = tb.check_transport_inbound("slack", "7", "/pair wrong")
    assert ok is False and msg and "Invalid" in msg

    ok, msg = tb.check_transport_inbound("slack", "7", "/pair sekret")
    assert ok is False and msg and "Paired" in msg

    assert tb.check_transport_inbound("slack", "7", "hello")[0] is True


@pytest.mark.parametrize("cfg, answered", [
    ({}, False),                                          # fresh install: nobody named yet
    ({"transport_require_allowlist": False}, False),      # what the settings template wrote into every install
    ({"transport_open_to_anyone": "true"}, False),        # only a real true opens it
    ({"transport_open_to_anyone": True}, True),           # the operator chose an open bot
])
def test_a_bot_with_no_allowlist_answers_only_if_the_operator_opened_it(isolated_repo_root, monkeypatch, cfg, answered):
    """A public bot is easy to find. With no allowlist and no pairing code it answered anyone, so a stranger
    could drive the operator's Layla. Reads the real config path, not a stubbed policy."""
    import runtime_safety

    monkeypatch.delenv("LAYLA_TRANSPORT_ALLOWLIST", raising=False)
    monkeypatch.delenv("LAYLA_TRANSPORT_PAIRING_SECRET", raising=False)
    monkeypatch.setattr(runtime_safety, "load_config", lambda: dict(cfg))
    ok, msg = tb.check_transport_inbound("telegram", "4242", "hi")
    assert ok is answered, (cfg, msg)
    if not answered:
        assert "telegram:4242" in (msg or ""), msg   # the refused person learns the id the operator must add
