"""Runtime-JWT protected incremental sync and restore APIs."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.services.oria_code_runtime_service import OriaCodeRuntimeService
from app.services.oria_code_runtime_sync_service import OriaCodeRuntimeSyncService
from app.services.oria_code_runtime_lease_service import OriaCodeRuntimeLeaseService

router = APIRouter(prefix="/oria-code", tags=["ORIA Code - Runtime Sync"])
registry = OriaCodeRuntimeService()
service = OriaCodeRuntimeSyncService()
lease_service = OriaCodeRuntimeLeaseService()


def _runtime_device(authorization: str | None) -> dict[str, Any]:
    if not authorization:
        raise HTTPException(401, "Authentification Runtime obligatoire.")
    token = authorization.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise HTTPException(401, "Jeton Runtime absent.")
    return registry.authenticate_access_token(token)


class RuntimeSyncFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=512)
    size: int = Field(strict=True, ge=0, le=104857600)
    sha256: str = Field(min_length=64, max_length=64)
    content_type: str | None = Field(default=None, max_length=128)


class RuntimeSyncPreparePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID
    base_checkpoint_id: UUID | None = None
    request_id: UUID
    files: list[RuntimeSyncFile] = Field(max_length=20000)


class RuntimeSyncCommitPayload(RuntimeSyncPreparePayload):
    request_id: UUID


class RuntimeSyncRestorePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID


class RuntimeProjectLeasePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID
    lease_token: UUID
    ttl_seconds: int = Field(default=90, ge=45, le=300)


@router.get("/runtime/sync/latest")
def get_latest_runtime_checkpoint(
    project_id: UUID = Query(),
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    device = _runtime_device(authorization)
    return {"success": True, **service.latest_checkpoint(device, str(project_id))}


@router.post("/runtime/sync/prepare")
def prepare_runtime_sync(
    payload: RuntimeSyncPreparePayload,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    device = _runtime_device(authorization)
    result = service.prepare_sync(device, payload.model_dump(mode="json"))
    return {"success": True, **result}


@router.post("/runtime/sync/commit")
def commit_runtime_sync(
    payload: RuntimeSyncCommitPayload,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    device = _runtime_device(authorization)
    result = service.commit_sync(device, payload.model_dump(mode="json"))
    return {"success": True, **result}


@router.post("/runtime/sync/restore/prepare")
def prepare_runtime_restore(
    payload: RuntimeSyncRestorePayload,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    device = _runtime_device(authorization)
    result = service.prepare_restore(device, str(payload.project_id))
    return {"success": True, **result}


@router.post("/runtime/leases/acquire")
def acquire_runtime_project_lease(
    payload: RuntimeProjectLeasePayload,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    device = _runtime_device(authorization)
    return {"success": True, **lease_service.acquire(device, payload.model_dump(mode="json"))}


@router.post("/runtime/leases/renew")
def renew_runtime_project_lease(
    payload: RuntimeProjectLeasePayload,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    device = _runtime_device(authorization)
    return {"success": True, **lease_service.renew(device, payload.model_dump(mode="json"))}


@router.post("/runtime/leases/release")
def release_runtime_project_lease(
    payload: RuntimeProjectLeasePayload,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    device = _runtime_device(authorization)
    return {"success": True, **lease_service.release(device, payload.model_dump(mode="json"))}
