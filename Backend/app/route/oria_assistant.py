"""HTTP API for ORIA Assistant v1. All public visitor data is server-mediated."""
from __future__ import annotations

import logging
import os
from io import BytesIO
from datetime import date
from decimal import Decimal
from typing import Literal

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ConfigDict

from app.core.supabase import supabase
from app.services.oria_assistant_banner_service import (
    MAX_BANNER_BYTES,
    AssistantBannerError,
    OriaAssistantBannerService,
)
from app.services.oria_commerce_service import CommerceError
from app.services.oria_commerce_catalog_service import OriaCommerceCatalogService
from app.services.oria_commerce_ticketing_service import OriaCommerceTicketingService
from app.services.oria_commerce_assistant_documents_service import (
    AssistantDocumentError,
    OriaCommerceAssistantDocumentsService,
)
from app.services.oria_assistant_service import (
    archive_owner_assistant,
    create_owner_assistant,
    delete_owner_assistant,
    get_owner_assistant,
    list_owner_archived_assistants,
    restore_owner_assistant,
    get_public_assistant,
    get_public_assistant_for_generation,
    list_visitor_conversations,
    list_owner_assistants,
    regenerate_owner_assistant_link,
    send_visitor_message,
    start_visitor_conversation,
    update_owner_assistant,
    assistant_ticketing_pack_eligible,
    visitor_messages,
    visitor_pending_request,
    visitor_conversation_status,
)
from app.services.oria_assistant_customer_service import (
    get_owner_conversation,
    link_ticket_order_customer,
    list_owner_conversations,
    register_visitor_push_subscription,
    send_owner_message,
    set_owner_takeover,
)
from app.services.oria_assistant_identity_service import (
    create_recovery_challenge,
    start_email_recovery,
    verify_email_recovery,
    verify_recovery_challenge,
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
    update_owner_request_workflow,
    list_visitor_request_workflows,
    submit_visitor_request_payment,
    cancel_visitor_request_workflow,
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

router = APIRouter(prefix="/assistant", tags=["ORIA Assistant"])
logger = logging.getLogger("oria_assistant.public")
assistant_documents_service = OriaCommerceAssistantDocumentsService(supabase)
assistant_ticketing_service = OriaCommerceTicketingService(supabase)
assistant_banner_service = OriaAssistantBannerService(supabase)
assistant_catalog_service = OriaCommerceCatalogService(supabase)


def _assistant_ticketing_run(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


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
    commerce_business_id: UUID | None = None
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
    commerce_business_id: UUID | None = None
    is_public: bool | None = None


class VisitorConversationStartPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visitor_token: str | None = Field(default=None, min_length=32, max_length=256)


class VisitorMessagePayload(BaseModel):
    request_id: str = Field(min_length=36, max_length=36)
    message: str = Field(min_length=1, max_length=8000)


class VisitorRequestConfirmationPayload(BaseModel):
    draft_id: UUID


class AssistantOwnerMessagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=6000)


class AssistantOwnerTakeoverPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


class VisitorPushSubscriptionKeys(BaseModel):
    p256dh: str = Field(min_length=40, max_length=300)
    auth: str = Field(min_length=10, max_length=300)


class VisitorPushSubscriptionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(min_length=20, max_length=2048, pattern=r"^https://")
    keys: VisitorPushSubscriptionKeys


class VisitorIdentityRecoveryVerifyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: UUID
    recovery_code: str = Field(min_length=12, max_length=20)


class VisitorIdentityEmailRecoveryStartPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=6, max_length=254)


class VisitorIdentityEmailRecoveryVerifyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: UUID
    code: str = Field(min_length=8, max_length=8, pattern=r"^[0-9]{8}$")


class AssistantTicketOrderPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    ticket_type_id: UUID
    quantity: int = Field(ge=1, le=8)
    buyer_name: str = Field(min_length=1, max_length=160)
    buyer_phone: str = Field(min_length=9, max_length=16, pattern=r"^\+[1-9][0-9]{7,14}$")
    buyer_email: str | None = Field(default=None, max_length=320)
    payment_method: Literal["airtel_money", "moov_money"]


class AssistantTicketPaymentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payer_name: str = Field(min_length=2, max_length=160)
    payer_phone: str = Field(min_length=9, max_length=16, pattern=r"^\+[1-9][0-9]{7,14}$")


class AssistantRequestAccessCodePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access_code: str = Field(min_length=4, max_length=32)


class AssistantRequestStatusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(min_length=3, max_length=20)


class AssistantRequestWorkflowPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["in_verification", "information_requested", "accepted", "rejected", "paid"]
    message: str | None = Field(default=None, max_length=2000)
    rejection_reason: str | None = Field(default=None, max_length=1200)
    payment_amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3, pattern=r"^[A-Za-z]{3}$")
    payment_instructions: str | None = Field(default=None, max_length=3000)
    payment_due_at: str | None = Field(default=None, max_length=50)
    confirm_payment: bool = False


class VisitorRequestPaymentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_method: Literal["airtel_money", "moov_money", "cash", "bank_transfer", "other"]
    payment_reference: str = Field(min_length=1, max_length=160)
    payer_name: str = Field(min_length=2, max_length=160)
    payer_phone: str = Field(min_length=7, max_length=40)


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
    business_id: UUID | None = None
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
    if any(value is None and key != "commerce_business_id" for key, value in values.items()):
        raise HTTPException(422, "Les champs transmis ne peuvent pas être nuls.")
    assistant = update_owner_assistant(owner_user_id, str(assistant_id), values)
    return {"success": True, "assistant": assistant}


@router.put("/assistants/{assistant_id}/banner")
async def owner_upload_assistant_banner(
    assistant_id: UUID,
    request: Request,
    owner_user_id: str = Depends(_owner_headers),
):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_BANNER_BYTES:
                raise HTTPException(413, "L'image dépasse la limite de 5 Mo.")
        except ValueError:
            raise HTTPException(400, "Taille de fichier invalide.") from None

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_BANNER_BYTES:
            raise HTTPException(413, "L'image dépasse la limite de 5 Mo.")
        chunks.append(chunk)
    try:
        result = assistant_banner_service.upload_banner(
            owner_user_id, str(assistant_id), b"".join(chunks), content_type,
        )
    except AssistantBannerError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return {"success": True, **result}


@router.delete("/assistants/{assistant_id}/banner")
def owner_delete_assistant_banner(
    assistant_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    try:
        result = assistant_banner_service.delete_banner(owner_user_id, str(assistant_id))
    except AssistantBannerError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return {"success": True, **result}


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


@router.get("/inbox/conversations")
def owner_list_assistant_conversations(
    assistant_id: UUID | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1000000),
    owner_user_id: str = Depends(_owner_headers),
):
    return list_owner_conversations(
        owner_user_id,
        assistant_id=str(assistant_id) if assistant_id else None,
        limit=limit,
        offset=offset,
    )


@router.get("/inbox/conversations/{conversation_id}")
def owner_get_assistant_conversation(
    conversation_id: UUID,
    owner_user_id: str = Depends(_owner_headers),
):
    return get_owner_conversation(owner_user_id, str(conversation_id))


@router.post("/inbox/conversations/{conversation_id}/messages", status_code=201)
def owner_send_assistant_message(
    conversation_id: UUID,
    payload: AssistantOwnerMessagePayload,
    owner_user_id: str = Depends(_owner_headers),
):
    return send_owner_message(owner_user_id, str(conversation_id), payload.message)


@router.patch("/inbox/conversations/{conversation_id}/takeover")
def owner_set_assistant_takeover(
    conversation_id: UUID,
    payload: AssistantOwnerTakeoverPayload,
    owner_user_id: str = Depends(_owner_headers),
):
    return set_owner_takeover(owner_user_id, str(conversation_id), payload.active)


@router.get("/requests/{request_id}")
def owner_get_assistant_request(request_id: UUID, owner_user_id: str = Depends(_owner_headers)):
    return {"success": True, "request": get_owner_request(owner_user_id, str(request_id))}


@router.patch("/requests/{request_id}/workflow")
def owner_update_assistant_request_workflow(
    request_id: UUID,
    payload: AssistantRequestWorkflowPayload,
    owner_user_id: str = Depends(_owner_headers),
):
    return update_owner_request_workflow(
        owner_user_id, str(request_id), payload.model_dump(mode="json"),
    )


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
@router.get("/commercial/access")
def owner_commercial_access(owner_user_id: str = Depends(_owner_headers)):
    """Expose the server-verified Assistant entitlement; never trust a frontend pack id."""
    return {
        "success": True,
        "assistant_eligible": assistant_ticketing_pack_eligible(owner_user_id),
    }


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
        business_id=str(payload.business_id) if payload.business_id else None,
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
    ticketing_events = []
    ticketing_enabled = False
    catalog_enabled = False
    owner_user_id = str(assistant.get("owner_user_id") or "")
    if assistant.get("commerce_business_id") and owner_user_id:
        catalog_enabled = True
    if assistant.get("commerce_business_id") and owner_user_id and assistant_ticketing_pack_eligible(owner_user_id):
        try:
            ticketing_events = _assistant_ticketing_run(
                assistant_ticketing_service.list_public_events_for_assistant, slug,
            )
            ticketing_enabled = bool(ticketing_events)
        except HTTPException:
            logger.exception("ORIA Assistant ticketing eligibility lookup failed (slug=%s)", slug)
    # No owner id, model id, prompt or private settings are exposed.
    return {
        "success": True,
        "assistant": {
            "name": assistant["name"],
            "description": assistant.get("description") or "",
            "welcome_message": assistant.get("welcome_message") or "Bonjour ! Comment puis-je vous aider ?",
            "slug": assistant["slug"],
            "ticketing_enabled": ticketing_enabled,
            "catalog_enabled": catalog_enabled,
            "ticketing_notice": (
                "La billetterie est activée pour les événements que l'entreprise a explicitement associés à ce service."
                if ticketing_enabled else ""
            ),
            "banner_url": assistant.get("banner_url"),
            "visitor_push_public_key": os.getenv("ORIA_COLLAB_VAPID_PUBLIC_KEY", "").strip() or None,
        },
    }

@router.post("/public/{slug}/conversations", status_code=201)
def public_start_conversation(
    slug: str,
    payload: VisitorConversationStartPayload | None = None,
):
    assistant = get_public_assistant(slug)
    return {"success": True, **start_visitor_conversation(
        assistant, visitor_token=payload.visitor_token if payload else None,
    )}


@router.get("/public/{slug}/conversations")
def public_list_conversations(
    slug: str,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    return {
        "success": True,
        "conversations": list_visitor_conversations(str(assistant["id"]), visitor_token or ""),
    }


@router.post("/public/{slug}/conversations/{conversation_id}/identity/recovery/start")
def public_start_identity_recovery(
    slug: str,
    conversation_id: UUID,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    return create_recovery_challenge(
        assistant=assistant,
        conversation_id=str(conversation_id),
        visitor_token=visitor_token or "",
    )


@router.post("/public/{slug}/conversations/{conversation_id}/identity/recovery/verify")
def public_verify_identity_recovery(
    slug: str,
    conversation_id: UUID,
    payload: VisitorIdentityRecoveryVerifyPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    return verify_recovery_challenge(
        assistant=assistant,
        conversation_id=str(conversation_id),
        visitor_token=visitor_token or "",
        challenge_id=str(payload.challenge_id),
        recovery_code=payload.recovery_code,
    )


@router.post("/public/{slug}/conversations/{conversation_id}/identity/recovery/email/start")
def public_start_identity_email_recovery(
    slug: str,
    conversation_id: UUID,
    payload: VisitorIdentityEmailRecoveryStartPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    return start_email_recovery(
        assistant=assistant,
        conversation_id=str(conversation_id),
        visitor_token=visitor_token or "",
        email=payload.email,
    )


@router.post("/public/{slug}/conversations/{conversation_id}/identity/recovery/email/verify")
def public_verify_identity_email_recovery(
    slug: str,
    conversation_id: UUID,
    payload: VisitorIdentityEmailRecoveryVerifyPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    return verify_email_recovery(
        assistant=assistant,
        conversation_id=str(conversation_id),
        visitor_token=visitor_token or "",
        challenge_id=str(payload.challenge_id),
        code=payload.code,
    )


@router.get("/public/{slug}/conversations/{conversation_id}/messages")
def public_get_messages(
    slug: str,
    conversation_id: UUID,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    messages = visitor_messages(str(assistant["id"]), str(conversation_id), visitor_token or "")
    pending_request = visitor_pending_request(str(assistant["id"]), str(conversation_id), visitor_token or "")
    conversation_status = visitor_conversation_status(
        str(assistant["id"]), str(conversation_id), visitor_token or "",
    )
    return {
        "success": True,
        "messages": messages,
        "pending_request": pending_request,
        **conversation_status,
    }


@router.post("/public/{slug}/conversations/{conversation_id}/push-subscriptions")
def public_register_visitor_push_subscription(
    slug: str,
    conversation_id: UUID,
    payload: VisitorPushSubscriptionPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    if not os.getenv("ORIA_COLLAB_VAPID_PUBLIC_KEY", "").strip():
        raise HTTPException(503, "Les notifications navigateur ne sont pas encore activées sur ce service.")
    try:
        result = register_visitor_push_subscription(
            assistant, str(conversation_id), visitor_token or "",
            payload.endpoint, payload.keys.p256dh, payload.keys.auth,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("ORIA Assistant visitor push registration failed")
        raise HTTPException(503, "Impossible d'activer les notifications pour cette conversation.") from exc
    return {"success": True, **result}


@router.get("/public/{slug}/catalog")
def public_assistant_catalog(slug: str):
    assistant = get_public_assistant(slug)
    owner_user_id = str(assistant.get("owner_user_id") or "")
    business_id = str(assistant.get("commerce_business_id") or "")
    if not business_id or not owner_user_id:
        return {"success": True, "catalog_enabled": False, "items": [], "events": []}
    try:
        items = assistant_catalog_service.list_public_items(business_id)
    except CommerceError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    events = []
    try:
        events = _assistant_ticketing_run(
            assistant_ticketing_service.list_public_events_for_assistant, slug,
        )
    except HTTPException:
        logger.exception("ORIA Assistant public catalog loaded but event projection failed (slug=%s)", slug)
    return {"success": True, "catalog_enabled": True, "items": items, "events": events}


@router.get("/public/{slug}/ticketing/events")
def public_assistant_ticket_events(slug: str):
    assistant = get_public_assistant(slug)
    if not assistant.get("commerce_business_id") or not assistant_ticketing_pack_eligible(str(assistant["owner_user_id"])):
        return {"success": True, "events": []}
    events = _assistant_ticketing_run(
        assistant_ticketing_service.list_public_events_for_assistant, slug,
    )
    return {"success": True, "events": events}


@router.post("/public/{slug}/conversations/{conversation_id}/ticket-orders", status_code=201)
def public_assistant_create_ticket_order(
    slug: str,
    conversation_id: UUID,
    payload: AssistantTicketOrderPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    if not assistant.get("commerce_business_id") or not assistant_ticketing_pack_eligible(str(assistant["owner_user_id"])):
        raise HTTPException(404, "La billetterie publique de cet assistant n'est pas disponible avec le pack actuel ou aucun événement n'est associé à ce service.")
    result = _assistant_ticketing_run(
        assistant_ticketing_service.create_assistant_order,
        slug,
        str(assistant["id"]),
        str(conversation_id),
        visitor_token or "",
        str(payload.request_id),
        payload.model_dump(),
    )
    order = result.get("order") if isinstance(result, dict) else None
    if isinstance(order, dict) and order.get("id"):
        link_ticket_order_customer(
            str(assistant["id"]), str(conversation_id), visitor_token or "", str(order["id"]),
        )
    return {"success": True, **result}


@router.get("/public/{slug}/conversations/{conversation_id}/ticket-orders")
def public_assistant_list_ticket_orders(
    slug: str,
    conversation_id: UUID,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    if not assistant.get("commerce_business_id") or not assistant_ticketing_pack_eligible(str(assistant["owner_user_id"])):
        raise HTTPException(404, "La billetterie publique de cet assistant n'est pas disponible avec le pack actuel ou aucun événement n'est associé à ce service.")
    orders = _assistant_ticketing_run(
        assistant_ticketing_service.list_assistant_orders,
        str(assistant["id"]), str(conversation_id), visitor_token or "",
    )
    return {"success": True, "orders": orders}


@router.post("/public/{slug}/conversations/{conversation_id}/ticket-orders/{order_id}/payment")
def public_assistant_submit_ticket_payment(
    slug: str,
    conversation_id: UUID,
    order_id: UUID,
    payload: AssistantTicketPaymentPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    if not assistant.get("commerce_business_id") or not assistant_ticketing_pack_eligible(str(assistant["owner_user_id"])):
        raise HTTPException(404, "La billetterie publique de cet assistant n'est pas disponible avec le pack actuel ou aucun événement n'est associé à ce service.")
    order = _assistant_ticketing_run(
        assistant_ticketing_service.submit_assistant_order_payment,
        str(assistant["id"]),
        str(conversation_id),
        visitor_token or "",
        str(order_id),
        payload.payer_name,
        payload.payer_phone,
    )
    return {
        "success": True,
        "order": order,
        "message": "Nom et numéro du compte payeur transmis. Le marchand vérifiera le transfert Airtel Money ou Moov Money avant toute émission de billet.",
    }


@router.get("/public/{slug}/conversations/{conversation_id}/documents/{document_id}")
def public_get_document(
    slug: str,
    conversation_id: UUID,
    document_id: UUID,
    download: bool = Query(default=False),
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    try:
        pdf_bytes, file_name = assistant_documents_service.get_public_pdf(
            str(assistant["id"]), str(conversation_id), str(document_id), visitor_token or "",
        )
    except AssistantDocumentError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    disposition = "attachment" if download else "inline"
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{file_name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/public/{slug}/conversations/{conversation_id}/requests")
def public_list_request_workflows(
    slug: str,
    conversation_id: UUID,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    requests = list_visitor_request_workflows(assistant, str(conversation_id), visitor_token or "")
    return {"success": True, "requests": requests}


@router.post("/public/{slug}/conversations/{conversation_id}/requests/{request_id}/payment")
def public_submit_request_payment(
    slug: str,
    conversation_id: UUID,
    request_id: UUID,
    payload: VisitorRequestPaymentPayload,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    return submit_visitor_request_payment(
        assistant, str(conversation_id), visitor_token or "", str(request_id), payload.model_dump(),
    )


@router.post("/public/{slug}/conversations/{conversation_id}/requests/{request_id}/cancel")
def public_cancel_request_workflow(
    slug: str,
    conversation_id: UUID,
    request_id: UUID,
    visitor_token: str | None = Header(default=None, alias="x-oria-visitor-token"),
):
    assistant = get_public_assistant(slug)
    return cancel_visitor_request_workflow(
        assistant, str(conversation_id), visitor_token or "", str(request_id),
    )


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
