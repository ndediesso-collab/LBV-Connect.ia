"""Owner-authenticated API for ORIA Code snapshots and restore."""
from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_code_snapshot_service import OriaCodeSnapshotService

router = APIRouter(prefix="/oria-code", tags=["ORIA Code - Snapshots"])
service = OriaCodeSnapshotService()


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
    if not authenticated_id or authenticated_id != user_id:
        raise HTTPException(403, "L'utilisateur authentifié ne correspond pas à la session.")
    return authenticated_id


def _owner_headers(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> str:
    return _authenticate_owner(user_id, authorization)


class SnapshotCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Literal["task_completed", "checkpoint", "before_restore", "manual"] = "manual"
    comment: str | None = Field(default=None, max_length=500)


@router.post("/projects/{project_id}/versions", status_code=201)
def create_snapshot(
    project_id: UUID,
    payload: SnapshotCreatePayload,
    owner_user_id: str = Depends(_owner_headers),
):
    version = service.create_snapshot(
        owner_user_id,
        str(project_id),
        reason=payload.reason,
        comment=payload.comment,
    )
    return {"success": True, "version": version}


@router.get("/projects/{project_id}/versions")
def list_snapshots(project_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {
        "success": True,
        "versions": service.list_versions(owner_user_id, str(project_id)),
    }


@router.post("/projects/{project_id}/versions/{version_id}/restore")
def restore_snapshot(
    project_id: UUID,
    version_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    result = service.restore_version(owner_user_id, str(project_id), str(version_id))
    return {"success": True, "restore": result}


@router.get("/projects/{project_id}/download")
def download_latest_snapshot(project_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {
        "success": True,
        **service.create_download_url(owner_user_id, str(project_id)),
    }


@router.get("/projects/{project_id}/versions/{version_id}/download")
def download_snapshot_version(
    project_id: UUID,
    version_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    return {
        "success": True,
        **service.create_download_url(owner_user_id, str(project_id), str(version_id)),
    }
