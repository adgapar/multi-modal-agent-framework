"""HTTP + WebSocket server for the browser demo.

Routes
  GET  /                         call simulator (call panel, phone with SMS, agent context)
  GET  /api/flows                available flows
  POST /api/sessions             create a call session for a flow
  GET  /api/sessions/{sid}       session snapshot
  POST /api/offer, PATCH         WebRTC signalling for the browser "phone call"
  GET  /c/{sid}                  the companion link (works on any device on the network)
  GET  /flows/{flow}/{path}      author-supplied page views
  WS   /ws/companion/{sid}       companion page <-> session
  WS   /ws/call/{sid}            call console: live events + typed caller input
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pydantic import BaseModel

from .session import CallSession
from .spec import FlowSpec, load_flows

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
load_dotenv(os.getenv("CALL_COMPANION_ENV_FILE", ROOT / ".env"))

FLOWS_DIR = Path(os.getenv("CALL_COMPANION_FLOWS", ROOT / "flows"))
FLOWS: dict[str, FlowSpec] = load_flows(FLOWS_DIR)
SESSIONS: dict[str, CallSession] = {}

webrtc_handler = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    if webrtc_handler is not None:
        await webrtc_handler.close()


app = FastAPI(title="Call Companion", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.middleware("http")
async def no_stale_assets(request, call_next):
    # Pages and views are edited while the server runs; make browsers (and the
    # nested companion iframes) revalidate instead of reusing an old copy.
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


def get_session(session_id: str) -> CallSession:
    session = SESSIONS.get(session_id)
    if session is None:
        raise HTTPException(404, "Unknown session")
    return session


# ------------------------------------------------------------------- pages


@app.get("/")
async def index():
    return FileResponse(WEB / "call.html")


@app.get("/c/{session_id}")
async def companion(session_id: str):
    get_session(session_id)
    return FileResponse(WEB / "companion.html")


@app.get("/flows/{flow_id}/{path:path}")
async def flow_asset(flow_id: str, path: str):
    flow = FLOWS.get(flow_id)
    file = flow.asset_path(path) if flow else None
    if file is None:
        raise HTTPException(404)
    return FileResponse(file)


# --------------------------------------------------------------------- api


@app.get("/api/info")
async def info(request: Request):
    """A LAN URL so the companion link can be opened on a real phone during demos."""
    import socket

    port = request.url.port or 80
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        return {"lan_base": None}
    return {"lan_base": f"http://{ip}:{port}"}


@app.get("/api/flows")
async def list_flows():
    return [
        {"id": f.id, "title": f.title, "description": f.description, "pages": len(f.pages)}
        for f in FLOWS.values()
    ]


class NewSession(BaseModel):
    flow_id: str


@app.post("/api/sessions")
async def create_session(body: NewSession, request: Request):
    flow = FLOWS.get(body.flow_id)
    if flow is None:
        raise HTTPException(404, "Unknown flow")
    session = CallSession(flow)
    SESSIONS[session.id] = session
    from .bot import voice_config
    from .services import missing_keys

    config = voice_config(session)
    return {
        "session_id": session.id,
        "companion_path": f"/c/{session.id}",
        "missing_keys": missing_keys(config),
        "services": config.describe(),
        "state": session.snapshot(),
    }


@app.get("/api/sessions/{session_id}")
async def session_state(session_id: str):
    return get_session(session_id).snapshot()


def _webrtc():
    global webrtc_handler
    if webrtc_handler is None:
        from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequestHandler

        webrtc_handler = SmallWebRTCRequestHandler()
    return webrtc_handler


@app.post("/api/offer")
async def offer(body: dict[str, Any], background_tasks: BackgroundTasks):
    from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequest

    from .bot import run_call, voice_config
    from .services import missing_keys

    request = SmallWebRTCRequest.from_dict(body)
    session = get_session((request.request_data or {}).get("session_id", ""))
    if missing := missing_keys(voice_config(session)):
        raise HTTPException(400, f"Missing configuration: {', '.join(missing)}")

    async def on_connection(connection):
        background_tasks.add_task(run_call, connection, session)

    return await _webrtc().handle_web_request(request=request, webrtc_connection_callback=on_connection)


@app.patch("/api/offer")
async def ice_candidate(body: dict[str, Any]):
    from pipecat.transports.smallwebrtc.request_handler import (
        IceCandidate,
        SmallWebRTCPatchRequest,
    )

    request = SmallWebRTCPatchRequest(
        pc_id=body["pc_id"], candidates=[IceCandidate(**c) for c in body.get("candidates", [])]
    )
    await _webrtc().handle_patch_request(request)
    return {"status": "success"}


# --------------------------------------------------------------- websockets


async def _pump(ws: WebSocket, session: CallSession, wanted: set[str] | None):
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def listener(event: dict[str, Any]) -> None:
        if wanted is None or event["type"] in wanted:
            queue.put_nowait(event)

    unsubscribe = session.subscribe(listener)

    async def sender():
        while True:
            await ws.send_json(await queue.get())

    return unsubscribe, asyncio.create_task(sender())


@app.websocket("/ws/companion/{session_id}")
async def companion_ws(ws: WebSocket, session_id: str):
    session = SESSIONS.get(session_id)
    await ws.accept()
    if session is None:
        await ws.close(code=4404)
        return
    await ws.send_json({"type": "state", "cause": {"kind": "hello"}, "state": session.snapshot()})
    unsubscribe, sender = await _pump(ws, session, {"state"})
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            if kind == "opened":
                await session.open_link()
            elif kind == "visibility":
                await session.set_visibility(bool(msg.get("visible")))
            elif kind == "action":
                result = await session.apply(
                    source="screen",
                    page_id=msg.get("page", ""),
                    page_token=msg.get("page_token"),
                    action_id=msg.get("action", ""),
                    inputs=msg.get("inputs") or {},
                )
                await session.emit({"type": "screen_action", "result": result.for_agent(), "action": result.action})
                await ws.send_json(
                    {
                        "type": "result",
                        "req": msg.get("req"),
                        "status": result.status,
                        "message": result.message,
                        "errors": result.errors,
                    }
                )
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        unsubscribe()
        await session.set_visibility(False)


@app.websocket("/ws/call/{session_id}")
async def call_ws(ws: WebSocket, session_id: str):
    session = SESSIONS.get(session_id)
    await ws.accept()
    if session is None:
        await ws.close(code=4404)
        return
    await ws.send_json({"type": "state", "cause": {"kind": "hello"}, "state": session.snapshot()})
    if session.agent_context:
        await ws.send_json({"type": "agent_context", "context": session.agent_context})
    unsubscribe, sender = await _pump(ws, session, None)
    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("type") == "say" and msg.get("text", "").strip():
                if session.inject_text is None:
                    await ws.send_json({"type": "error", "message": "Start the call first."})
                else:
                    await session.inject_text(msg["text"].strip())
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        unsubscribe()


def main() -> None:
    import uvicorn

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "7860"))
    logger.info(f"Call Companion on http://localhost:{port}  (flows: {', '.join(FLOWS)})")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
