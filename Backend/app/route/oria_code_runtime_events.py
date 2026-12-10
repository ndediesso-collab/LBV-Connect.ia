"""Runtime-authenticated event ingestion endpoint."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from uuid import UUID

from app.services.oria_code_runtime_service import OriaCodeRuntimeService
from app.services.oria_code_runtime_event_service import OriaCodeRuntimeEventService

router = APIRouter(prefix="/oria-code", tags=["ORIA Code - Runtime Events"])
registry = OriaCodeRuntimeService()
service = OriaCodeRuntimeEventService()


class RuntimeEventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    device_id: UUID
    project_id: UUID | None = None
    task_id: UUID | None = None
    event_type: str = Field(min_length=1, max_length=40)
    payload: dict = Field(default_factory=dict)
    signature: str = Field(min_length=40, max_length=128)


@router.post("/runtime/events")
def ingest_runtime_event(
    payload: RuntimeEventPayload,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    if not authorization:
        raise HTTPException(401, "Authentification Runtime obligatoire.")
    token = authorization.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise HTTPException(401, "Jeton Runtime absent.")
    device = registry.authenticate_access_token(token)
    return {"success": True, **service.accept_event(device, payload.model_dump(mode="json"))}
