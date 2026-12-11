"""Native ORIA Code project/task API. OpenCode is not called from these routes yet."""
from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_code_project_service import OriaCodeProjectService
from app.services.oria_code_runtime_service import OriaCodeRuntimeService
from app.repositories.oria_code_runtime_event_repository import OriaCodeRuntimeEventRepository

router = APIRouter(prefix="/oria-code", tags=["ORIA Code"])
service = OriaCodeProjectService()
runtime_service = OriaCodeRuntimeService()
runtime_event_repository = OriaCodeRuntimeEventRepository()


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
    if not authenticated_id:
        raise HTTPException(401, "Utilisateur non authentifié.")
    if authenticated_id != str(user_id):
        raise HTTPException(403, "La session ne correspond pas au compte transmis.")
    return authenticated_id


def _owner_headers(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
) -> str:
    return _authenticate_owner(user_id, authorization)


class ProjectCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=1000)


class ProjectRenamePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=80)


class TaskCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=8000)


@router.get("/projects")
def list_projects(
    include_archived: bool = Query(default=False),
    owner_user_id: str = Depends(_owner_headers),
):
    return {"success": True, "projects": service.list_projects(owner_user_id, include_archived=include_archived)}


@router.post("/projects", status_code=201)
def create_project(payload: ProjectCreatePayload, owner_user_id: str = Depends(_owner_headers)):
    project = service.create_project(owner_user_id, payload.model_dump())
    return {"success": True, "project": project}


@router.get("/projects/{project_id}")
def get_project(project_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "project": service.get_project(owner_user_id, str(project_id))}


@router.patch("/projects/{project_id}")
def rename_project(
    project_id: UUID,
    payload: ProjectRenamePayload,
    owner_user_id: str = Depends(_owner_headers),
):
    return {"success": True, "project": service.rename_project(owner_user_id, str(project_id), payload.name)}


@router.post("/projects/{project_id}/archive")
def archive_project(project_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "project": service.archive_project(owner_user_id, str(project_id), archived=True)}


@router.post("/projects/{project_id}/restore")
def restore_project(project_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "project": service.archive_project(owner_user_id, str(project_id), archived=False)}


@router.post("/projects/{project_id}/tasks", status_code=201)
def create_project_task(
    project_id: UUID,
    payload: TaskCreatePayload,
    owner_user_id: str = Depends(_owner_headers),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    task, created = service.create_task(owner_user_id, str(project_id), payload.prompt, idempotency_key)
    return {"success": True, "created": created, "task": task}


@router.get("/projects/{project_id}/tasks")
def list_project_tasks(project_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "tasks": service.list_tasks(owner_user_id, str(project_id))}


@router.get("/tasks/{task_id}")
def get_task(task_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "task": service.get_task(owner_user_id, str(task_id))}


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    task = service.get_task(owner_user_id, str(task_id))
    project_id = str(task.get("project_id") or "")
    if task.get("status") not in {"queued", "preparing", "running", "verifying", "saving"}:
        raise HTTPException(409, "Cette tâche ne peut plus être interrompue.")
    try:
        # A task can be cancelled before the Runtime has emitted its first event.
        # Resolve its recipient from the durable dispatch message first.
        device_id = runtime_service.get_device_for_task(
            owner_user_id, project_id, str(task_id)
        )
        if not device_id:
            device_id = runtime_event_repository.get_device_for_task(
                owner_user_id, project_id, str(task_id)
            )
        if not device_id:
            devices = runtime_service.list_devices(owner_user_id)
            active = [row for row in devices if row.get("status") == "active"]
            active.sort(key=lambda row: str(row.get("last_seen_at") or ""), reverse=True)
            device_id = str(active[0].get("id")) if active else None
        if not device_id:
            raise HTTPException(409, "Aucun ordinateur associé ne peut recevoir l'annulation.")
        runtime_service.enqueue_message(
            device_id=device_id,
            user_id=owner_user_id,
            project_id=project_id,
            message_type="cancel",
            idempotency_key=f"oria-code-cancel-{task_id}",
            payload={"task_id": str(task_id)},
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Impossible de transmettre l'annulation au Runtime.") from exc

    # The Runtime may consume the message and emit its signed cancellation event
    # before this HTTP request finishes. Treat that race as a successful cancel.
    try:
        cancelled = service.cancel_task(owner_user_id, str(task_id))
    except HTTPException as exc:
        current = service.get_task(owner_user_id, str(task_id))
        if current.get("status") != "cancelled":
            raise exc
        cancelled = current
    return {"success": True, "task": cancelled}
