"""
WebSocket router — /ws endpoint for real-time bidirectional communication.

Uses services.ws_manager.ConnectionManager for connection lifecycle management.
"""
from __future__ import annotations

import json
import logging
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from services.infrastructure.ws_manager import manager as ws_manager

logger = logging.getLogger("layla")
router = APIRouter(tags=["websocket"])


async def _ws_check_auth(websocket: WebSocket) -> bool:
    """Validate remote auth for WebSocket connections.

    Reads the ``token`` query parameter and checks it via
    ``services.auth.check_auth``.  Returns *True* if the connection is
    authorised, *False* (after closing the socket) otherwise.
    """
    try:
        import runtime_safety
        cfg = runtime_safety.load_config()
    except Exception:
        cfg = {}  # can't load config → treat as local/dev

    from services.safety.origin_guard import cross_site_reason, outside_peer_reason

    if outside_peer_reason(websocket.client.host if websocket.client else None, cfg):
        await websocket.close(code=4003, reason="remote access is off")
        return False
    # The HTTP middleware never sees a socket upgrade, and a browser lets any page open one.
    if cross_site_reason("WEBSOCKET", websocket.url.path, websocket.headers, cfg):
        logger.warning("WS refused: cross-site origin %r", websocket.headers.get("origin") or "")
        await websocket.close(code=4003, reason="cross-site request")
        return False

    if not cfg.get("remote_enabled"):
        return True

    from services.safety.auth import _is_localhost, real_client_ip, require_auth_always

    # Trust loopback only for a DIRECT connection (not a tunnel/proxy that
    # forwards from 127.0.0.1) — see real_client_ip.
    _socket_host = websocket.client.host if websocket.client else None
    client_host, _via_proxy = real_client_ip(websocket.headers, _socket_host)
    if _is_localhost(client_host) and not _via_proxy and not require_auth_always(cfg):
        return True

    token = websocket.query_params.get("token", "")

    from services.safety.auth import check_auth

    ok, reason = check_auth(token, client_host or "", cfg)
    if ok:
        return True

    # Reject: close with 4003 (policy violation) before accept
    logger.warning("WS auth denied  host=%s  reason=%s", client_host, reason)
    await websocket.close(code=4003, reason=f"unauthorized: {reason}")
    return False


@router.websocket("/ws")
async def websocket_main(websocket: WebSocket):
    """Main WebSocket endpoint for bidirectional communication.

    Query params:
        client_id — optional identifier for the client (defaults to a UUID).
        room      — optional room/channel name (defaults to "general").

    On connect the server sends a welcome message.  The endpoint then loops,
    receiving JSON messages and dispatching them through the connection
    manager.  Disconnects and unexpected errors are handled gracefully.
    """
    # P0-2: Authenticate before accepting the WebSocket upgrade
    if not await _ws_check_auth(websocket):
        return

    client_id: str = websocket.query_params.get("client_id", str(uuid.uuid4()))
    room: str = websocket.query_params.get("room", "general")

    await ws_manager.connect(websocket, client_id=client_id, room=room)
    logger.info("WS connected  client_id=%s  room=%s", client_id, room)

    try:
        await websocket.send_json({
            "type": "welcome",
            "client_id": client_id,
            "room": room,
            "message": "Connected to Layla WebSocket.",
        })

        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({
                    "type": "error",
                    "message": "Malformed JSON payload.",
                })
                continue

            await ws_manager.handle_client_message(
                websocket, client_id=client_id, room=room, data=data,
            )

    except WebSocketDisconnect:
        logger.info("WS disconnected  client_id=%s  room=%s", client_id, room)
    except Exception as exc:  # noqa: BLE001
        logger.exception("WS error  client_id=%s: %s", client_id, exc)
        try:
            await websocket.send_json({
                "type": "error",
                "message": "Internal error. Check server logs.",
            })
        except Exception:  # noqa: BLE001
            pass  # connection may already be closed
    finally:
        await ws_manager.disconnect(client_id)


@router.websocket("/ws/stream/{session_id}")
async def websocket_stream(websocket: WebSocket, session_id: str):
    """Session-specific streaming endpoint.

    Subscribes the client to real-time updates for a particular agent
    session.  The *room* is set to the ``session_id`` so that broadcasts
    targeting the session reach only the relevant subscribers.

    Query params:
        client_id — optional identifier for the client (defaults to a UUID).
    """
    # P0-2: Authenticate before accepting the WebSocket upgrade
    if not await _ws_check_auth(websocket):
        return

    client_id: str = websocket.query_params.get("client_id", str(uuid.uuid4()))
    room: str = session_id

    await ws_manager.connect(websocket, client_id=client_id, room=room)
    logger.info(
        "WS stream connected  client_id=%s  session_id=%s", client_id, session_id,
    )

    try:
        await websocket.send_json({
            "type": "welcome",
            "client_id": client_id,
            "session_id": session_id,
            "message": f"Streaming session {session_id}.",
        })

        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({
                    "type": "error",
                    "message": "Malformed JSON payload.",
                })
                continue

            await ws_manager.handle_client_message(
                websocket, client_id=client_id, room=room, data=data,
            )

    except WebSocketDisconnect:
        logger.info(
            "WS stream disconnected  client_id=%s  session_id=%s",
            client_id, session_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "WS stream error  client_id=%s  session_id=%s: %s",
            client_id, session_id, exc,
        )
        try:
            await websocket.send_json({
                "type": "error",
                "message": "Internal error. Check server logs.",
            })
        except Exception:  # noqa: BLE001
            pass
    finally:
        await ws_manager.disconnect(client_id)


@router.get("/ws/clients")
async def list_connected_clients():
    """Return the list of currently connected WebSocket clients.

    Response shape::

        {"ok": true, "clients": [...], "count": N}
    """
    clients = ws_manager.list_clients()
    return {"ok": True, "clients": clients, "count": len(clients)}
