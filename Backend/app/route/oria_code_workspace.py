"""Authenticated ORIA Code workspace, session and file APIs."""
from __future__ import annotations

from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import Response

from app.core.supabase import supabase
from app.services.oria_code_workspace_service import OriaCodeWorkspaceService
from app.services.oria_code_cloud_workspace_service import OriaCodeCloudWorkspaceService

router = APIRouter(prefix="/oria-code", tags=["ORIA Code - Workspace"])
service = OriaCodeWorkspaceService()
cloud_service = OriaCodeCloudWorkspaceService()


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


@router.post("/projects/{project_id}/workspace/session")
def connect_workspace_session(
    project_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    return {"success": True, "session": service.connect_session(owner_user_id, str(project_id))}


@router.get("/projects/{project_id}/files")
def list_project_files(
    project_id: UUID,
    directory: str = Query(default="", max_length=512),
    owner_user_id: str = Depends(_owner_headers),
):
    return {
        "success": True,
        "directory": directory,
        "files": service.list_files(owner_user_id, str(project_id), directory),
    }


@router.get("/projects/{project_id}/files/content")
def read_project_file(
    project_id: UUID,
    path: str = Query(min_length=1, max_length=512),
    owner_user_id: str = Depends(_owner_headers),
):
    return {"success": True, **service.read_text_file(owner_user_id, str(project_id), path)}


@router.get("/projects/{project_id}/files/download")
def download_project_file(
    project_id: UUID,
    path: str = Query(min_length=1, max_length=512),
    owner_user_id: str = Depends(_owner_headers),
):
    item = service.download_file(owner_user_id, str(project_id), path)
    disposition_name = quote(item["filename"], safe="")
    return Response(
        content=item["content"],
        media_type=item["media_type"],
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{disposition_name}",
            "Content-Length": str(len(item["content"])),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# Oria Code 5.5: browse only from confirmed private cloud checkpoints.
@router.get("/projects/{project_id}/cloud-files")
def list_cloud_project_files(
    project_id: UUID,
    directory: str = Query(default="", max_length=512),
    owner_user_id: str = Depends(_owner_headers),
):
    files = cloud_service.list_files(owner_user_id, str(project_id), directory)
    return {
        "success": True,
        "directory": directory,
        "files": files,
        "checkpoint": cloud_service.checkpoint_info(owner_user_id, str(project_id)),
    }


@router.get("/projects/{project_id}/cloud-files/content")
def read_cloud_project_file(
    project_id: UUID,
    path: str = Query(min_length=1, max_length=512),
    owner_user_id: str = Depends(_owner_headers),
):
    return {"success": True, **cloud_service.read_text_file(owner_user_id, str(project_id), path)}


@router.get("/projects/{project_id}/cloud-files/download")
def download_cloud_project_file(
    project_id: UUID,
    path: str = Query(min_length=1, max_length=512),
    owner_user_id: str = Depends(_owner_headers),
):
    item = cloud_service.download_file(owner_user_id, str(project_id), path)
    disposition_name = quote(item["filename"], safe="")
    return Response(
        content=item["content"],
        media_type=item["media_type"],
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{disposition_name}",
            "Content-Length": str(len(item["content"])),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
