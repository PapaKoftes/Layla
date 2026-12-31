"""Refuse requests another website sends from the operator's own browser.

Layla listens on localhost without a login, and a browser lets any page send requests there: a form post
needs no permission from the server. Such a page could switch safe_mode off or turn on tool_approval_bypass.
The Host check stops DNS rebinding, not this, because the Host header is the real one.

Browsers mark these requests themselves and a page cannot forge the marks: ``Origin`` on every write and
WebSocket, ``Sec-Fetch-Site`` on everything in current browsers. Programs (curl, the MCP bridge, the
launcher) send neither and are unaffected.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit

_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _same_place(origin: str, host: str) -> bool:
    """Origin and Host name the same host and port. The scheme may differ: a TLS tunnel ends before Layla."""
    try:
        o = urlsplit(origin)
        h = urlsplit("//" + host)
        default = _DEFAULT_PORTS.get(o.scheme)
        if not o.hostname or default is None:
            return False  # "null", file://, chrome-extension://
        return o.hostname == h.hostname and (o.port or default) == (h.port or default)
    except ValueError:
        return False


def _is_page(path: str) -> bool:
    """Pages a link on another site may open. Opening one changes nothing."""
    return path in ("/", "/docs", "/redoc") or path == "/ui" or path.startswith("/ui/")


def outside_peer_reason(socket_host: str | None, cfg: dict | None = None) -> str:
    """Why a caller that is not this computer must be refused while remote access is off, or "".

    The autostart task and the Windows service listen on every network address, and the Host check trusts a header
    any program can write, so without this a device on the same network needs no login. In the container image the
    caller is always the container network; there the published port decides who gets in.
    """
    from services.safety.auth import _is_localhost

    if (cfg or {}).get("remote_enabled") or os.getenv("LAYLA_IN_CONTAINER") == "1" or _is_localhost(socket_host):
        return ""
    return "request from another device while remote access is off"


def cross_site_reason(method: str, path: str, headers, cfg: dict | None = None) -> str:
    """Why this request must be refused, or "". ``method`` is "WEBSOCKET" for a socket upgrade."""
    # A page can only attach this header after a CORS preflight, which Layla answers for named origins only.
    if (headers.get("authorization") or "").strip():
        return ""
    origin = (headers.get("origin") or "").strip()
    named = {str(o).strip().rstrip("/").lower() for o in ((cfg or {}).get("remote_cors_origins") or []) if str(o).strip() != "*"}
    if origin.lower() in named:
        return ""
    if method.upper() not in _READ_METHODS and origin and not _same_place(origin, headers.get("host") or ""):
        return "cross-site request"
    if (headers.get("sec-fetch-site") or "").strip().lower() in ("cross-site", "same-site"):
        if method.upper() in ("GET", "HEAD"):
            opened = (headers.get("sec-fetch-mode") or "").strip().lower() == "navigate"
            return "" if opened and _is_page(path) else "cross-site request"
        if method.upper() != "OPTIONS":
            return "cross-site request"
    return ""
