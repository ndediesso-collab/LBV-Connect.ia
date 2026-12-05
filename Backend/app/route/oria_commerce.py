"""Private ORIA Commerce HTTP endpoints, independent from Collaboratif."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_commerce_service import (
    CommerceAuthenticationError, CommerceError, OriaCommerceService,
    verify_supabase_access_token,
)
from app.services.oria_commerce_assistant_documents_service import (
    AssistantDocumentError, MAX_PDF_BYTES, OriaCommerceAssistantDocumentsService,
)

router = APIRouter(prefix="/commerce", tags=["ORIA Commerce"])
commerce_service = OriaCommerceService(supabase)
assistant_documents_service = OriaCommerceAssistantDocumentsService(supabase)


def authenticated_user(authorization: str | None = Header(default=None, alias="authorization")) -> str:
    try:
        return verify_supabase_access_token(supabase, authorization)
    except CommerceAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Authentification Supabase requise ou invalide.") from exc


def _run(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


class CreateBusinessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=140)
    legal_name: str | None = Field(default=None, max_length=180)
    description: str | None = Field(default=None, max_length=2000)
    business_type: str | None = Field(default=None, max_length=80)
    country_code: str = Field(min_length=2, max_length=2)
    currency: str = Field(min_length=3, max_length=3)
    timezone: str = Field(default="Africa/Libreville", min_length=1, max_length=80)


class UpdateActivityBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=140)
    description: str | None = Field(default=None, max_length=2000)
    business_type: str | None = Field(default=None, max_length=80)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    timezone: str | None = Field(default=None, min_length=1, max_length=80)


class InviteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contact_type: Literal["email", "phone"]
    contact: str = Field(min_length=1, max_length=320)
    role: Literal["admin", "operator", "reader"]
    expires_in_seconds: int = Field(default=604800, ge=3600, le=2592000)


class AcceptInvitationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret: str = Field(min_length=32, max_length=256)


class UpdateMemberBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["admin", "operator", "reader"] | None = None
    status: Literal["active", "suspended", "revoked"] | None = None


@router.post("/activities", status_code=201)
@router.post("/businesses", status_code=201)
def create_business(body: CreateBusinessBody, user_id: str = Depends(authenticated_user)):
    return _run(commerce_service.create_business, user_id, body.model_dump())


@router.get("/activities")
@router.get("/businesses")
def list_businesses(user_id: str = Depends(authenticated_user)):
    return {"businesses": _run(commerce_service.list_businesses, user_id)}


@router.get("/activities/{business_id}")
@router.get("/businesses/{business_id}")
def get_business_context(business_id: str, user_id: str = Depends(authenticated_user)):
    return _run(commerce_service.get_context, user_id, business_id)


@router.patch("/activities/{business_id}")
@router.patch("/businesses/{business_id}")
def update_activity(business_id: str, body: UpdateActivityBody,
                    user_id: str = Depends(authenticated_user)):
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(status_code=422, detail="Indique au moins une information à modifier.")
    return _run(commerce_service.update_business, user_id, business_id, fields)


@router.get("/businesses/{business_id}/members")
def list_members(business_id: str, user_id: str = Depends(authenticated_user)):
    return {"members": _run(commerce_service.list_members, user_id, business_id)}


@router.get("/businesses/{business_id}/assistant-requests")
def list_business_assistant_requests(
    business_id: str,
    status: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=120),
    assistant_id: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    user_id: str = Depends(authenticated_user),
):
    """Commerce inbox over existing Assistant request rows; never creates a second request."""
    requests = _run(
        commerce_service.list_assistant_requests,
        user_id,
        business_id,
        status=status,
        limit=limit,
        offset=offset,
        search=q,
        assistant_id=assistant_id,
    )
    return {"requests": requests, "limit": limit, "offset": offset}


@router.post("/businesses/{business_id}/assistant-requests/{request_id}/validate")
def validate_business_assistant_request(
    business_id: str,
    request_id: str,
    user_id: str = Depends(authenticated_user),
):
    try:
        validation = assistant_documents_service.validate_request(user_id, business_id, request_id)
    except AssistantDocumentError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return {"success": True, "validation": validation}


@router.post("/businesses/{business_id}/assistant-requests/{request_id}/documents", status_code=201)
async def publish_business_assistant_pdf(
    business_id: str,
    request_id: str,
    request: Request,
    document_type: Literal["ticket", "receipt", "other"] = Query(...),
    title: str = Query(..., min_length=1, max_length=160),
    file_name: str = Query(..., min_length=1, max_length=180),
    user_id: str = Depends(authenticated_user),
):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/pdf":
        raise HTTPException(415, "Seuls les fichiers PDF sont acceptés.")
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_PDF_BYTES:
            raise HTTPException(413, "Le PDF ne peut pas dépasser 15 Mo.")
        chunks.append(chunk)
    pdf_bytes = b"".join(chunks)
    try:
        document = assistant_documents_service.publish_pdf(
            user_id, business_id, request_id,
            document_type=document_type, title=title,
            file_name=file_name, pdf_bytes=pdf_bytes,
        )
    except AssistantDocumentError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return {"success": True, "document": document}



@router.post("/businesses/{business_id}/invitations", status_code=201)
def issue_invitation(business_id: str, body: InviteBody, user_id: str = Depends(authenticated_user)):
    return _run(commerce_service.issue_invitation, user_id, business_id,
        contact_type=body.contact_type, contact=body.contact, role=body.role,
        expires_in_seconds=body.expires_in_seconds)


@router.post("/invitations/accept")
def accept_invitation(body: AcceptInvitationBody, user_id: str = Depends(authenticated_user)):
    return _run(commerce_service.accept_invitation, user_id, body.secret)


@router.delete("/businesses/{business_id}/invitations/{invitation_id}")
def revoke_invitation(business_id: str, invitation_id: str, user_id: str = Depends(authenticated_user)):
    return _run(commerce_service.revoke_invitation, user_id, business_id, invitation_id)


@router.patch("/businesses/{business_id}/members/{member_id}")
def update_member(business_id: str, member_id: str, body: UpdateMemberBody,
                  user_id: str = Depends(authenticated_user)):
    if body.role is None and body.status is None:
        raise HTTPException(status_code=422, detail="Indiquez un rôle ou un statut à modifier.")
    return _run(commerce_service.update_member, user_id, business_id, member_id,
                role=body.role, status=body.status)


@router.post("/businesses/{business_id}/archive")
def archive_business(business_id: str, user_id: str = Depends(authenticated_user)):
    return _run(commerce_service.archive_business, user_id, business_id)