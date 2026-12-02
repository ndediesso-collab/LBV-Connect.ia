"""HTTP API for ORIA Assistant v1. All public visitor data is server-mediated."""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Literal

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, ConfigDict

from app.core.supabase import supabase
from app.services.oria_assistant_service import (
    archive_owner_assistant,
    create_owner_assistant,
    delete_owner_assistant,
    get_owner_assistant,
    list_owner_archived_assistants,
    restore_owner_assistant,
    get_public_assistant,
    get_public_assistant_for_generation,
    list_owner_assistants,
    regenerate_owner_assistant_link,
    send_visitor_message,
    start_visitor_conversation,
    update_owner_assistant,
    visitor_messages,
    visitor_pending_request,
)
from app.services.oria_assistant_requests_service import (
    cancel_visitor_request_draft,
    confirm_visitor_request,
    get_owner_request,
    list_owner_requests,
    list_owner_requests_page,
    update_owner_request_status,
    assign_owner_request_access_code,
    validate_owner_request_entry,
)
from app.services.oria_assistant_sales_service import (
    create_owner_commercial_sale,
    get_owner_commercial_sale_for_request,
    update_owner_commercial_sale,
)
from app.services.oria_assistant_commercial_service import (
    generate_owner_commercial_report,
    get_owner_commercial_model_options,
    get_owner_commercial_report,
    get_owner_commercial_summary,
    list_owner_commercial_reports,
)
from app.services.oria_whatsapp_connection_service import (
    WhatsAppConnectionError,
    complete_phone_registration,
    disconnect_owner_connection,
    public_connection_status,
    public_signup_config,
    start_embedded_signup,
)

router = APIRouter(prefix="/assistant", tags=["ORIA Assistant"])
logger = logging.getLogger("oria_assistant.public")


class AssistantCreatePayload(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=300)
    instructions: str = Field(min_length=10, max_length=12000)
    welcome_message: str = Field(default="Bonjour ! Comment puis-je vous aider ?", max_length=500)
    business_name: str = Field(default="", max_length=120)
    business_email: str = Field(default="", max_length=254)
    business_phone: str = Field(default="", max_length=40)
    whatsapp_number: str = Field(default="", max_length=40)
    collection_instructions: str = Field(default="", max_length=8000)
    timezone: str = Field(default="Africa/Libreville", min_length=1, max_length=80)
    is_public: bool = False


class AssistantUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    instructions: str | None = Field(default=None, min_length=10, max_length=12000)
    welcome_message: str | None = Field(default=None, max_length=500)
    business_name: str | None = Field(default=None, max_length=120)
    business_email: str | None = Field(default=None, max_length=254)
    business_phone: str | None = Field(default=None, max_length=40)
    whatsapp_number: str | None = Field(default=None, max_length=40)
    collection_instructions: str | None = Field(default=None, max_length=8000)
    timezone: str | None = Field(default=None, min_length=1, max_length=80)
    is_public: bool | None = None


class VisitorMessagePayload(BaseModel):
    request_id: str = Field(min_length=36, max_length=36)
    message: str = Field(min_length=1, max_length=8000)

class WhatsAppEmbeddedSignupPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_id: UUID
    assistant_id: UUID
    code: str = Field(min_length=20, max_length=4096)
    phone_number_id: str = Field(min_length=5, max_length=32, pattern=r"^[0-9]+$")
    messaging_account_id: str = Field(min_length=5, max_length=32, pattern=r"^[0-9]+$")
    meta_business_id: str | None = Field(default=None, max_length=32, pattern=r"^[0-9]+$")
    is_on_biz_app: bool = False


class WhatsAppRegistrationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    business_id: UUID
    pin: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")


class VisitorRequestConfirmationPayload(BaseModel):
    draft_id: UUID


class AssistantRequestAccessCodePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access_code: str = Field(min_length=4, max_length=32)


class AssistantRequestStatusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(min_length=3, max_length=20)


# ORIA_COMMERCIAL_CHANTIER1: payloads pour le suivi des ventes
class AssistantCommercialSaleCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    outcome: Literal["open", "won", "lost"]
    product_or_service: str | None = Field(default=None, max_length=180)
    quoted_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    collected_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=18, decimal_places=2)
    currency: str = Field(default="XAF", min_length=3, max_length=3, pattern="^[A-Za-z]{3}$")
    sale_date: date | None = None
    notes: str | None = Field(default=None, max_length=3000)


class AssistantCommercialSaleUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["open", "won", "lost"] | None = None
    product_or_service: str | None = Field(default=None, max_length=180)
    quoted_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    collected_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=2)
    currency: str | None = Field(default=None, min_length=3, max_length=3, pattern="^[A-Za-z]{3}$")
    sale_date: date | None = None
    notes: str | None = Field(default=None, max_length=3000)


# ORIA_COMMERCIAL_CHANTIER2: contrat de génération des bilans IA
class AssistantCommercialReportPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_date: date
    end_date: date
    assistant_id: UUID | None = None
    model: str = Field(min_length=1, max_length=120)


def _authenticate_owner(
    user_id: str | None,
    authorization: str | None,
) -> str:
    if not user_id or not authorization:
        raise HTTPException(401, "Authentification ORIA obligatoire.")
    token = authorization.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise HTTPException(401, "Session ORIA expirée.")
    try:
        response = supabase.auth.get_user(token)
        user = response.user
    except Exception as exc:
        raise HTTPException(401, "Session ORIA invalide ou expirée.") from exc
    if user is None:
        raise HTTPException(401, "Utilisateur non authentifié.")
    authenticated_id = str(user.id)
    if authenticated_id != str(user_id):
        raise HTTPException(403, "La session ne correspond pas au compte transmis.")
    return authenticated_id


def _owner_headers(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
) -> str:
    return _authenticate_owner(user_id, authorization)


@router.get("/assistants")
def owner_list_assistants(owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "assistants": list_owner_assistants(owner_user_id)}

# ORIA Commerce C3.2 — WhatsApp Business onboarding (Meta credentials stay server-side).
@router.get("/whatsapp/config")
def owner_whatsapp_signup_config(owner_user_id: str = Depends(_owner_headers)):
    return public_signup_config()


@router.get("/whatsapp/connection")
def owner_whatsapp_connection_status(
    business_id: UUID = Query(...),
    owner_user_id: str = Depends(_owner_headers),
):
    return public_connection_status(owner_user_id, str(business_id))


@router.post("/whatsapp/connect")
def owner_connect_whatsapp(
    payload: WhatsAppEmbeddedSignupPayload,
    owner_user_id: str = Depends(_owner_headers),
):
    try:
        return start_embedded_signup(
            owner_user_id=owner_user_id,
            business_id=str(payload.business_id),
            assistant_id=str(payload.assistant_id),
            code=payload.code,
            phone_number_id=payload.phone_number_id,
            messaging_account_id=payload.messaging_account_id,
            meta_business_id=payload.meta_business_id,
            is_on_biz_app=payload.is_on_biz_app,
        )
    except WhatsAppConnectionError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.post("/whatsapp/complete-registration")
def owner_complete_whatsapp_registration(
    payload: WhatsAppRegistrationPayload,
    owner_user_id: str = Depends(_owner_headers),
):
    try:
        return complete_phone_registration(
            owner_user_id=owner_user_id,
            business_id=str(payload.business_id),
            pin=payload.pin,
        )
    except WhatsAppConnectionError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.delete("/whatsapp/connection")
def owner_disconnect_whatsapp(
    business_id: UUID = Query(...),
    owner_user_id: str = Depends(_owner_headers),
):
    try:
        return disconnect_owner_connection(
            owner_user_id=owner_user_id, business_id=str(business_id),
        )
    except WhatsAppConnectionError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/assistants/archived")
def owner_list_archived_assistants(owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "assistants": list_owner_archived_assistants(owner_user_id)}


@router.post("/assistants", status_code=201)
def owner_create_assistant(
    payload: AssistantCreatePayload,
    owner_user_id: str = Depends(_owner_headers),
):
    assistant = create_owner_assistant(owner_user_id, payload.model_dump())
    return {"success": True, "assistant": assistant}


@router.get("/assistants/{assistant_id}")
def owner_get_assistant(assistant_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "assistant": get_owner_assistant(owner_user_id, str(assistant_id))}


@router.patch("/assistants/{assistant_id}")
def owner_update_assistant(
    assistant_id: UUID,
    payload: AssistantUpdatePayload,
    owner_user_id: str = Depends(_owner_headers),
):
    values = payload.model_dump(exclude_unset=True)
    if any(value is None for value in values.values()):
        raise HTTPException(422, "Les champs transmis ne peuvent pas être nuls.")
    assistant = update_owner_assistant(owner_user_id, str(assistant_id), values)
    return {"success": True, "assistant": assistant}


@router.post("/assistants/{assistant_id}/regenerate-link")
def owner_regenerate_assistant_link(assistant_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    assistant = regenerate_owner_assistant_link(owner_user_id, str(assistant_id))
    return {"success": True, "assistant": assistant}


@router.post("/assistants/{assistant_id}/archive")
def owner_archive_assistant(assistant_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    assistant = archive_owner_assistant(owner_user_id, str(assistant_id))
    return {"success": True, "archived": True, "assistant": assistant}


@router.post("/assistants/{assistant_id}/restore")
def owner_restore_assistant(assistant_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    assistant = restore_owner_assistant(owner_user_id, str(assistant_id))
    return {"success": True, "restored": True, "assistant": assistant}


@router.delete("/assistants/{assistant_id}")
def owner_delete_assistant(assistant_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    # Backward compatibility: this legacy route now archives instead of deleting.
    delete_owner_assistant(owner_user_id, str(assistant_id))
    return {"success": True, "archived": True}


@router.get("/requests")
def owner_list_assistant_requests(
    assistant_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    owner_user_id: str = Depends(_owner_headers),
):
    return {"success": True, "requests": list_owner_requests(
        owner_user_id, assistant_id=assistant_id, status=status,
    )}


@router.get("/requests/search")
def owner_search_assistant_requests(
    q: str | None = Query(default=None, max_length=120),
    assistant_id: UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1000000),
    owner_user_id: str = Depends(_owner_headers),
):
    page = list_owner_requests_page(
        owner_user_id,
        assistant_id=str(assistant_id) if assistant_id else None,
        status=status,
        search=q,
        limit=limit,
        offset=offset,
    )
    return {"success": True, **page}


@router.get("/requests/{request_id}")
def owner_get_assistant_request(request_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "request": get_owner_request(owner_user_id, str(request_id))}


@router.patch("/requests/{request_id}/access-code")
def owner_assign_assistant_request_access_code(
    request_id: UUID,
    payload: AssistantRequestAccessCodePayload,
    owner_user_id: str = Depends(_owner_headers),
):
    request = assign_owner_request_access_code(owner_user_id, str(request_id), payload.access_code)
    return {"success": True, "request": request}


@router.post("/requests/{request_id}/entry/validate")
def owner_validate_assistant_request_entry(
    request_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    request = validate_owner_request_entry(owner_user_id, str(request_id))
    return {"success": True, "request": request}


@router.patch("/requests/{request_id}")
def owner_update_assistant_request(
    request_id: UUID,
    payload: AssistantRequestStatusPayload,
    owner_user_id: str = Depends(_owner_headers),
):
    return {"success": True, "request": update_owner_request_status(
        owner_user_id, str(request_id), payload.status,
    )}


# ORIA_COMMERCIAL_CHANTIER1: endpoints privés pour les résultats commerciaux
@router.get("/commercial/sales")
def owner_get_commercial_sale(
    request_id: UUID = Query(...),
    owner_user_id: str = Depends(_owner_headers),
):
    sale = get_owner_commercial_sale_for_request(owner_user_id, str(request_id))
    return {"success": True, "sale": sale}


@router.post("/commercial/sales", status_code=201)
def owner_create_commercial_sale(
    payload: AssistantCommercialSaleCreatePayload,
    owner_user_id: str = Depends(_owner_headers),
):
    sale = create_owner_commercial_sale(owner_user_id, payload.model_dump(mode="json"))
    return {"success": True, "sale": sale}


@router.patch("/commercial/sales/{sale_id}")
def owner_update_commercial_sale(
    sale_id: UUID,
    payload: AssistantCommercialSaleUpdatePayload,
    owner_user_id: str = Depends(_owner_headers),
):
    values = payload.model_dump(exclude_unset=True, mode="json")
    if "outcome" in values and values["outcome"] is None:
        raise HTTPException(422, "Le résultat commercial ne peut pas être nul.")
    if "currency" in values and values["currency"] is None:
        raise HTTPException(422, "La devise ne peut pas être nulle.")
    if "collected_amount" in values and values["collected_amount"] is None:
        raise HTTPException(422, "Le montant encaissé ne peut pas être nul.")
    sale = update_owner_commercial_sale(owner_user_id, str(sale_id), values)
    return {"success": True, "sale": sale}


# ORIA_COMMERCIAL_CHANTIER2: moteur statistique, catalogue et rapports IA
@router.get("/commercial/models")
def owner_commercial_model_options(owner_user_id: str = Depends(_owner_headers)):
    return get_owner_commercial_model_options(owner_user_id)


@router.get("/commercial/summary")
def owner_commercial_summary(
    start_date: date = Query(...),
    end_date: date = Query(...),
    assistant_id: UUID | None = Query(default=None),
    compare: bool = Query(default=True),
    owner_user_id: str = Depends(_owner_headers),
):
    summary = get_owner_commercial_summary(
        owner_user_id, start_date=start_date.isoformat(), end_date=end_date.isoformat(),
        assistant_id=str(assistant_id) if assistant_id else None, compare=compare,
    )
    return {"success": True, "summary": summary}


@router.get("/commercial/reports")
def owner_list_commercial_reports(
    assistant_id: UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    owner_user_id: str = Depends(_owner_headers),
):
    reports = list_owner_commercial_reports(
        owner_user_id, assistant_id=str(assistant_id) if assistant_id else None,
        limit=limit, offset=offset,
    )
    return {"success": True, "reports": reports}


@router.post("/commercial/reports", status_code=201)
async def owner_generate_commercial_report(
    payload: AssistantCommercialReportPayload,
    owner_user_id: str = Depends(_owner_headers),
):
    return await generate_owner_commercial_report(
        owner_user_id, start_date=payload.start_date.isoformat(),
        end_date=payload.end_date.isoformat(), model=payload.model,
        assistant_id=str(payload.assistant_id) if payload.assistant_id else None,
    )


@router.get("/commercial/reports/{report_id}")
def owner_get_commercial_report(
    report_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    report = get_owner_commercial_report(owner_user_id, str(report_id))
    return {"success": True, "report": report}


@router.get("/public/{slug}")
def public_assistant_info(slug: str):
    assistant = get_public_assistant(slug)
    # No owner id, model id, prompt or private settings are exposed.
    return {
        "success": True,
        "assistant": {
            "name": assistant["name"],
            "description": assistant.get("description") or "",
            "welcome_message": assistant.get("welcome_message") or "Bonjour ! Comment puis-je vous aider ?",
            "slug": assistant["slug"],
        },
    }


@router.post("/public/{slug}/conversations", status_code=201)
def public_start_conversation(slug: str):
    assistant = get_public_assistant(slug)
    return {"success": True, **start_visitor_conversation(assistant)}


@router.get("/public/{slug}/conversations/{conversation_id}/messages")
def public_get_messages(
    slug: str,
    conversation_id: UUID,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    messages = visitor_messages(str(assistant["id"]), str(conversation_id), visitor_token or "")
    pending_request = visitor_pending_request(str(assistant["id"]), str(conversation_id), visitor_token or "")
    return {"success": True, "messages": messages, "pending_request": pending_request}


@router.post("/public/{slug}/conversations/{conversation_id}/requests/confirm")
def public_confirm_request(
    slug: str,
    conversation_id: UUID,
    payload: VisitorRequestConfirmationPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant_for_generation(slug)
    return confirm_visitor_request(
        assistant=assistant,
        conversation_id=str(conversation_id),
        visitor_token=visitor_token or "",
        draft_id=str(payload.draft_id),
    )


@router.post("/public/{slug}/conversations/{conversation_id}/requests/cancel")
def public_cancel_request_draft(
    slug: str,
    conversation_id: UUID,
    payload: VisitorRequestConfirmationPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant_for_generation(slug)
    return cancel_visitor_request_draft(
        assistant=assistant,
        conversation_id=str(conversation_id),
        visitor_token=visitor_token or "",
        draft_id=str(payload.draft_id),
    )


@router.post("/public/{slug}/conversations/{conversation_id}/messages")
def public_send_message(
    slug: str,
    conversation_id: UUID,
    payload: VisitorMessagePayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant_for_generation(slug)
    try:
        return send_visitor_message(
            assistant=assistant,
            conversation_id=str(conversation_id),
            visitor_token=visitor_token or "",
            request_id=payload.request_id,
            message=payload.message,
        )
    except HTTPException:
        raise
    except Exception:
        # Log the full traceback server-side without recording visitor message text or tokens.
        logger.exception(
            "ORIA Assistant public message failed (slug=%s, conversation_id=%s)",
            slug,
            str(conversation_id),
        )
        raise HTTPException(
            status_code=503,
            detail="Le service rencontre un problème temporaire. Réessaie dans un instant.",
        )

# ORIA_ASSISTANT_CHANTIER3: company-name payload
