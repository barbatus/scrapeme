"""Browser Session API — lifecycle only.

  1. Client POST /sessions → a worker opens an isolated browser context.
     The response carries the session token and the gateway WebSocket URL.
  2. Client connects to the gateway and speaks CDP (plus Foxbridge.* commands);
     see app/services/browser_client.py. The API is not in that path.
  3. The gateway calls GET /sessions/{id}/authorize to validate the token and
     learn which browser pod to relay to.
  4. Client DELETE /sessions/{id}, or the session idles out.
"""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from app.services.session_registry import SessionInfo, session_registry
from app.settings import settings

router = APIRouter(prefix="/v2/sessions", tags=["browser"])

READY_TIMEOUT = 60  # seconds


class CreateSessionRequest(BaseModel):
    url: str | None = None
    use_proxy: bool = True  # Evomi residential, sticky for the session's lifetime
    # Exit IPs from this country (ISO 3166 alpha-2, e.g. "PL"); any country if unset.
    proxy_country: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")


class CreateSessionResponse(BaseModel):
    session_id: str
    token: str
    ws_url: str


class SessionStatusResponse(BaseModel):
    session_id: str
    status: str


class AuthorizeResponse(BaseModel):
    upstream: str


@router.post("", response_model=CreateSessionResponse)
async def create_session(req: CreateSessionRequest) -> CreateSessionResponse:
    from app.pipeline.worker import sessions_app

    session_id = secrets.token_hex(8)
    token = secrets.token_urlsafe(32)
    await session_registry.create(session_id, token)
    sessions_app.send_task(
        "app.pipeline.browser_session_task.open_browser_session",
        kwargs={
            "session_id": session_id,
            "url": req.url,
            "use_proxy": req.use_proxy,
            "proxy_country": req.proxy_country,
        },
        queue="browser-session",
        expires=READY_TIMEOUT,  # never start a session nobody is waiting for
    )

    if not await session_registry.wait_for_ready(session_id, timeout=READY_TIMEOUT):
        await session_registry.delete(session_id)
        raise HTTPException(503, "No browser capacity available, try again shortly")
    return CreateSessionResponse(
        session_id=session_id,
        token=token,
        ws_url=f"{settings.gateway_public_url}/sessions/{session_id}",
    )


@router.get("/{session_id}", response_model=SessionStatusResponse)
async def get_session(session_id: str) -> SessionStatusResponse:
    info = await session_registry.get(session_id)
    if not info:
        raise HTTPException(404, "Session not found")
    return SessionStatusResponse(session_id=session_id, status=info.status)


@router.delete("/{session_id}")
async def close_session(session_id: str, authorization: str = Header("")) -> dict[str, str]:
    await _authorized_session(session_id, authorization)
    await session_registry.close(session_id)
    return {"status": "closed"}


@router.get("/{session_id}/authorize", response_model=AuthorizeResponse)
async def authorize(session_id: str, authorization: str = Header("")) -> AuthorizeResponse:
    """Called by the gateway: check the client's token, return the pod to relay to.

    Also counts as client activity, so the gateway calls it periodically while
    a connection is in use.
    """
    info = await _authorized_session(session_id, authorization)
    if info.status != "ready":
        raise HTTPException(409, f"Session not ready: {info.status}")
    await session_registry.touch(session_id)
    return AuthorizeResponse(upstream=info.cdp_ws)


async def _authorized_session(session_id: str, authorization: str) -> SessionInfo:
    info = await session_registry.get(session_id)
    token = authorization.removeprefix("Bearer").strip()
    # Same answer for a missing session and a wrong token.
    if not info or not secrets.compare_digest(token, info.token):
        raise HTTPException(404, "Session not found")
    return info
