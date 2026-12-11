"""Owner-authenticated Oria Code agent planning and Runtime dispatch API."""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_code_agent_service import OriaCodeAgentService
from app.repositories.oria_code_runtime_event_repository import OriaCodeRuntimeEventRepository

router = APIRouter(prefix="/oria-code", tags=["ORIA Code - Agent"])
service = OriaCodeAgentService()
event_repository = OriaCodeRuntimeEventRepository()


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


class AgentPlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=32000)


@router.get("/wallet")
def get_code_wallet(owner_user_id: str = Depends(_owner_headers)):
    try:
        wallet = service.repository.get_wallet(owner_user_id)
    except Exception as exc:
        raise HTTPException(503, "Le portefeuille Oria Code est temporairement indisponible.") from exc
    return {"success": True, "wallet": wallet}


@router.get("/projects/{project_id}/agent/plans/latest")
def get_latest_agent_plan(project_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "plan": service.get_latest_pending_plan(owner_user_id, str(project_id))}


@router.post("/projects/{project_id}/agent/plans", status_code=201)
def create_agent_plan(
    project_id: UUID,
    payload: AgentPlanPayload,
    owner_user_id: str = Depends(_owner_headers),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    return service.create_plan(owner_user_id, str(project_id), payload.prompt, idempotency_key or "")


@router.post("/projects/{project_id}/agent/plans/{plan_id}/apply")
def apply_agent_plan(
    project_id: UUID,
    plan_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    return service.apply_plan(owner_user_id, str(project_id), str(plan_id))


@router.post("/projects/{project_id}/checkpoint", status_code=202)
def request_project_checkpoint(
    project_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    return service.request_checkpoint(owner_user_id, str(project_id))


@router.post("/projects/{project_id}/agent/run", status_code=202)
def run_oria_code_agent(
    project_id: UUID,
    payload: AgentPlanPayload,
    owner_user_id: str = Depends(_owner_headers),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    return service.dispatch_task(
        owner_user_id, str(project_id), payload.prompt, idempotency_key or ""
    )


@router.get("/projects/{project_id}/agent/tasks/{task_id}/events")
def get_oria_code_task_events(
    project_id: UUID,
    task_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    service.project_service.get_project(owner_user_id, str(project_id))
    task = service.project_service.get_task(owner_user_id, str(task_id))
    if str(task.get("project_id") or "") != str(project_id):
        raise HTTPException(404, "Tâche introuvable dans ce projet.")
    try:
        events = event_repository.list_task_events(
            owner_user_id, str(project_id), str(task_id)
        )
    except Exception as exc:
        raise HTTPException(503, "Le journal d'activité Oria Code est indisponible.") from exc
    return {"success": True, "events": events, "task_id": str(task_id)}
