"""Owner-authenticated Runtime registry and outbound WebSocket channel."""
from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_code_runtime_service import OriaCodeRuntimeService

router = APIRouter(prefix="/oria-code", tags=["ORIA Code - Runtime"])
service = OriaCodeRuntimeService()
logger = logging.getLogger("oria_code.runtime")


def _authenticate_owner(user_id: str | None, authorization: str | None) -> str:
    if not user_id or not authorization:
        raise HTTPException(401, "Authentification ORIA obligatoire.")
    token = authorization.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise HTTPException(401, "Session ORIA expirée.")
    try:
        response = supabase.auth.get_user(token)
        user = getattr(response, "user", None)
        if user is None and isinstance(response, dict):
            user = response.get("user")
    except Exception as exc:
        raise HTTPException(401, "Session ORIA invalide ou expirée.") from exc
    authenticated_id = str(getattr(user, "id", "") or "")
    if not authenticated_id and isinstance(user, dict):
        authenticated_id = str(user.get("id") or "")
    if not authenticated_id or authenticated_id != str(user_id):
        raise HTTPException(403, "L'utilisateur authentifié ne correspond pas à la session.")
    return authenticated_id


def _owner_headers(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> str:
    return _authenticate_owner(user_id, authorization)


class RuntimeEnrollmentRedemption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enrollment_token: str = Field(min_length=32, max_length=128)
    device_name: str = Field(min_length=1, max_length=80)
    platform: str = Field(min_length=1, max_length=20)
    runtime_version: str = Field(min_length=1, max_length=40)
    public_key: str = Field(min_length=40, max_length=64)


class RuntimeTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: UUID
    timestamp: int
    nonce: str = Field(min_length=16, max_length=128)
    signature: str = Field(min_length=40, max_length=128)


@router.post("/runtime/enrollments", status_code=201)
def create_runtime_enrollment(owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, **service.create_enrollment(owner_user_id)}


@router.post("/runtime/enroll", status_code=201)
def redeem_runtime_enrollment(payload: RuntimeEnrollmentRedemption):
    return {"success": True, "device": service.redeem_enrollment(payload.model_dump())}


@router.post("/runtime/token")
def issue_runtime_token(payload: RuntimeTokenRequest):
    return {"success": True, **service.issue_access_token(payload.model_dump())}


@router.get("/runtime/devices")
def list_runtime_devices(owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "devices": service.list_devices(owner_user_id)}


@router.post("/runtime/devices/{device_id}/revoke")
def revoke_runtime_device(device_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "device": service.revoke_device(owner_user_id, str(device_id))}


@router.websocket("/runtime/ws")
async def runtime_websocket(websocket: WebSocket):
    await websocket.accept()
    try:
        try:
            first = await asyncio.wait_for(websocket.receive_json(), timeout=10.0)
        except asyncio.TimeoutError:
            await websocket.close(code=4408, reason="Authentification Runtime expirée")
            return
        if not isinstance(first, dict) or first.get("type") != "authenticate":
            await websocket.close(code=4401, reason="Authentification Runtime requise")
            return
        token = str(first.get("access_token") or "")
        try:
            device = service.authenticate_access_token(token)
        except HTTPException:
            await websocket.close(code=4401, reason="Jeton Runtime invalide")
            return

        device_id = str(device["id"])
        user_id = str(device["user_id"])
        ack_cursor = max(0, int(device.get("ack_cursor") or 0))
        last_sent = ack_cursor
        await websocket.send_json({
            "type": "ready",
            "protocol": 1,
            "device_id": device_id,
            "resume_cursor": ack_cursor,
            "heartbeat_interval_seconds": 20,
        })
        service.touch_device(device_id, user_id)

        while True:
            if int(device.get("token_expires_at") or 0) <= service.server_time():
                await websocket.close(code=4401, reason="Jeton Runtime expiré")
                return

            try:
                frame = await asyncio.wait_for(websocket.receive_json(), timeout=1.0)
            except asyncio.TimeoutError:
                frame = None

            if frame is not None:
                if not isinstance(frame, dict):
                    await websocket.close(code=1008, reason="Message Runtime invalide")
                    return
                frame_type = frame.get("type")
                if frame_type == "heartbeat":
                    service.touch_device(device_id, user_id)
                    await websocket.send_json({"type": "heartbeat_ack", "server_time": service.server_time()})
                elif frame_type == "ack":
                    cursor = frame.get("cursor")
                    ack_cursor = service.acknowledge_message(device_id, user_id, cursor)
                    service.touch_device(device_id, user_id)
                    await websocket.send_json({"type": "ack_confirmed", "ack_cursor": ack_cursor})
                else:
                    await websocket.close(code=1008, reason="Type de message Runtime non autorisé")
                    return

            pending = service.pending_messages(device_id, user_id, last_sent)
            for item in pending:
                sequence = int(item.get("sequence") or 0)
                if sequence <= last_sent:
                    continue
                await websocket.send_json({
                    "type": "message",
                    "protocol": 1,
                    "id": item.get("id"),
                    "cursor": sequence,
                    "message_type": item.get("message_type"),
                    "project_id": item.get("project_id"),
                    "payload": item.get("payload") or {},
                    "signature": item.get("signature"),
                    "created_at": item.get("created_at"),
                })
                last_sent = sequence
    except WebSocketDisconnect:
        return
    except HTTPException as exc:
        try:
            close_code = 4401 if exc.status_code == 401 else 4403 if exc.status_code == 403 else 1011
            await websocket.close(code=close_code, reason="Canal Runtime interrompu")
        except Exception:
            pass
    except Exception:
        logger.exception("Runtime WebSocket closed unexpectedly")
        try:
            await websocket.close(code=1011, reason="Canal Runtime temporairement indisponible")
        except Exception:
            pass
