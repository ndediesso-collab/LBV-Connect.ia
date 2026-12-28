"""Authenticated organizer and public checkout endpoints for ORIA Commerce ticketing."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import logging
from io import BytesIO
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.supabase import supabase
from app.services.oria_commerce_assistant_documents_service import (
    AssistantDocumentError,
    OriaCommerceAssistantDocumentsService,
)
from app.services.oria_commerce_service import (
    CommerceAuthenticationError,
    CommerceError,
    verify_supabase_access_token,
)
from app.services.oria_commerce_ticketing_service import OriaCommerceTicketingService
from app.services.oria_commerce_ticket_delivery_service import OriaCommerceTicketDeliveryService
from app.services.oria_assistant_banner_service import MAX_BANNER_BYTES, AssistantBannerError
from app.services.oria_commerce_ticket_banner_service import OriaCommerceTicketBannerService
from app.services.oria_commerce_operations_service import OriaCommerceOperationsService
from app.services.marzpay_service import MarzPayClient, MarzPayError


logger = logging.getLogger("oria.commerce.ticketing")

router = APIRouter(prefix="/commerce", tags=["ORIA Commerce Ticketing"])
public_router = APIRouter(prefix="/public/commerce", tags=["ORIA Public Ticketing"])
ticketing_service = OriaCommerceTicketingService(supabase)
ticket_banner_service = OriaCommerceTicketBannerService(supabase, ticketing_service)
assistant_documents_service = OriaCommerceAssistantDocumentsService(supabase)
operations_service = OriaCommerceOperationsService(supabase)
ticket_delivery_service = OriaCommerceTicketDeliveryService(
    supabase, ticketing_service, operations_service
)
marzpay_client = MarzPayClient()


def authenticated_user(
    authorization: str | None = Header(default=None, alias="authorization"),
) -> str:
    try:
        return verify_supabase_access_token(supabase, authorization)
    except CommerceAuthenticationError as exc:
        raise HTTPException(status_code=401, detail="Authentification Supabase requise ou invalide.") from exc


def _run(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _safe_token_log(token: str) -> str:
    import hashlib
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()[:12]


def _deliver_ticket_to_assistant(user_id: str, event_id: str, order_id: str) -> dict:
    """Generate the C3 QR PDF and publish it privately in the buyer's Assistant chat."""
    try:
        payload = ticketing_service.get_order_for_manager(user_id, event_id, order_id)
        order = payload.get("order") or {}
        if order.get("payment_status") != "paid" or order.get("source") != "assistant":
            return {"status": "not_ready", "detail": "Cette commande n'est pas une commande Assistant payée."}
        return assistant_documents_service.publish_ticket_order_pdf(
            user_id, event_id, order_id, payload,
        )
    except AssistantDocumentError as exc:
        logger.warning("Assistant ticket publication failed (order_id=%s, status=%s)", order_id, exc.status_code)
        return {"status": "failed", "detail": exc.detail}
    except CommerceError as exc:
        logger.warning("Assistant ticket order lookup failed (order_id=%s, status=%s)", order_id, exc.status_code)
        return {"status": "failed", "detail": "Impossible de récupérer les billets C3 pour cette commande."}
    except Exception:
        logger.exception("Unexpected Assistant ticket publication error (order_id=%s)", order_id)
        return {"status": "failed", "detail": "Le paiement est confirmé, mais la livraison dans la boutique a échoué."}


class EventBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=180)
    description: str | None = Field(default=None, max_length=5000)
    venue: str = Field(min_length=1, max_length=220)
    starts_at: datetime
    ends_at: datetime | None = None
    sales_open_at: datetime | None = None
    sales_close_at: datetime | None = None
    airtel_money_number: str | None = Field(default=None, max_length=24)
    moov_money_number: str | None = Field(default=None, max_length=24)
    payment_instructions: str | None = Field(default=None, max_length=2000)

    @field_validator("starts_at", "ends_at", "sales_open_at", "sales_close_at")
    @classmethod
    def require_explicit_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("La date doit inclure un fuseau horaire explicite.")
        return value


class TicketTypeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    unit_price: int = Field(ge=0, le=100000000)
    quantity_total: int = Field(ge=1, le=1000000)


class TicketTypeUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    unit_price: int = Field(ge=0, le=100000000)
    quantity_total: int = Field(ge=1, le=1000000)
    is_active: bool = True


class EventStatusBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["draft", "published", "cancelled", "completed"]


class ManualOrderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_type_id: UUID
    quantity: int = Field(ge=1, le=8)
    buyer_name: str = Field(min_length=1, max_length=160)
    buyer_phone: str = Field(min_length=9, max_length=16, pattern=r"^\+[1-9][0-9]{7,14}$")
    buyer_email: str | None = Field(default=None, max_length=320)
    payment_method: Literal["airtel_money", "moov_money", "cash", "other"]
    payer_name: str | None = Field(default=None, max_length=160)
    payer_phone: str | None = Field(default=None, max_length=16)
    payment_note: str | None = Field(default=None, max_length=1000)


class ValidatePaymentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_reference: str | None = Field(default=None, min_length=3, max_length=120)
    note: str | None = Field(default=None, max_length=1000)


class RefundOrderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=1000)


class CheckinBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    qr_token: UUID


class PublicOrderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_type_id: UUID
    quantity: int = Field(ge=1, le=8)
    buyer_name: str = Field(min_length=1, max_length=160)
    buyer_phone: str = Field(min_length=9, max_length=16, pattern=r"^\+[1-9][0-9]{7,14}$")
    buyer_email: str | None = Field(default=None, max_length=320)
    payer_name: str = Field(min_length=2, max_length=160)
    payer_phone: str = Field(min_length=9, max_length=16, pattern=r"^\+[1-9][0-9]{7,14}$")
    payment_method: Literal["airtel_money", "moov_money"]


class PublicPaymentSubmissionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access_token: str = Field(min_length=32, max_length=256)
    # Optional compatibility for reservations created by pre-C11 clients.
    payer_name: str | None = Field(default=None, min_length=2, max_length=160)
    payer_phone: str | None = Field(default=None, min_length=9, max_length=16, pattern=r"^\+[1-9][0-9]{7,14}$")

class EventAssistantLinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assistant_id: UUID
    enabled: bool


@router.get("/businesses/{business_id}/events")
def list_events(business_id: UUID, user_id: str = Depends(authenticated_user)):
    return {"events": _run(ticketing_service.list_events, user_id, str(business_id))}


@router.post("/businesses/{business_id}/events", status_code=201)
def create_event(
    business_id: UUID,
    body: EventBody,
    user_id: str = Depends(authenticated_user),
):
    event = _run(ticketing_service.create_event, user_id, str(business_id), body.model_dump())
    return {"event": event, "public_url_path": f"/e/{event['slug']}"}


@router.get("/events/{event_id}")
def get_event(event_id: UUID, user_id: str = Depends(authenticated_user)):
    return {"event": _run(ticketing_service.get_event, user_id, str(event_id))}

@router.put("/events/{event_id}/banner")
async def upload_event_ticket_banner(
    event_id: UUID,
    request: Request,
    user_id: str = Depends(authenticated_user),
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
        result = ticket_banner_service.upload_banner(
            user_id, str(event_id), b"".join(chunks), content_type,
        )
    except AssistantBannerError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except CommerceError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return {"success": True, **result}


@router.delete("/events/{event_id}/banner")
def delete_event_ticket_banner(
    event_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    try:
        result = ticket_banner_service.delete_banner(user_id, str(event_id))
    except AssistantBannerError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except CommerceError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return {"success": True, **result}


@router.get("/events/{event_id}/assistant-links")
def list_event_assistant_links(event_id: UUID, user_id: str = Depends(authenticated_user)):
    return {"assistants": _run(ticketing_service.list_event_assistant_links, user_id, str(event_id))}


@router.put("/events/{event_id}/assistant-links")
def set_event_assistant_link(
    event_id: UUID,
    body: EventAssistantLinkBody,
    user_id: str = Depends(authenticated_user),
):
    result = _run(
        ticketing_service.set_event_assistant_link,
        user_id, str(event_id), str(body.assistant_id), body.enabled,
    )
    return {"success": True, "link": result}



@router.patch("/events/{event_id}")
def update_event(
    event_id: UUID,
    body: EventBody,
    user_id: str = Depends(authenticated_user),
):
    event = _run(ticketing_service.update_event, user_id, str(event_id), body.model_dump())
    return {"event": event}


@router.delete("/events/{event_id}")
def archive_event(
    event_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    event = _run(ticketing_service.archive_event, user_id, str(event_id))
    return {"success": True, "event": event}


@router.post("/events/{event_id}/status")
def set_event_status(
    event_id: UUID,
    body: EventStatusBody,
    user_id: str = Depends(authenticated_user),
):
    event = _run(ticketing_service.set_event_status, user_id, str(event_id), body.status)
    return {"event": event}


@router.get("/events/{event_id}/ticket-types")
def list_ticket_types(event_id: UUID, user_id: str = Depends(authenticated_user)):
    return {"ticket_types": _run(ticketing_service.list_ticket_types, user_id, str(event_id))}


@router.post("/events/{event_id}/ticket-types", status_code=201)
def create_ticket_type(
    event_id: UUID,
    body: TicketTypeBody,
    user_id: str = Depends(authenticated_user),
):
    ticket_type = _run(ticketing_service.create_ticket_type, user_id, str(event_id), body.model_dump())
    return {"ticket_type": ticket_type}


@router.patch("/events/{event_id}/ticket-types/{ticket_type_id}")
def update_ticket_type(
    event_id: UUID,
    ticket_type_id: UUID,
    body: TicketTypeUpdateBody,
    user_id: str = Depends(authenticated_user),
):
    ticket_type = _run(
        ticketing_service.update_ticket_type,
        user_id, str(event_id), str(ticket_type_id), body.model_dump(),
    )
    return {"ticket_type": ticket_type}


@router.get("/events/{event_id}/orders")
def list_orders(event_id: UUID, user_id: str = Depends(authenticated_user)):
    return {"orders": _run(ticketing_service.list_orders, user_id, str(event_id))}


@router.post("/events/{event_id}/orders/manual", status_code=201)
def create_manual_order(
    event_id: UUID,
    body: ManualOrderBody,
    user_id: str = Depends(authenticated_user),
):
    order = _run(ticketing_service.create_manual_order, user_id, str(event_id), body.model_dump())
    result = {"order": order, "ticket_access_url": order.get("ticket_access_url")}
    if order.get("payment_status") == "paid":
        result["email_delivery"] = _run(
            ticket_delivery_service.send_paid_order_email,
            user_id, str(event_id), str(order["id"]),
        )
    return result


@router.post("/events/{event_id}/orders/{order_id}/validate-payment")
def validate_order_payment(
    event_id: UUID,
    order_id: UUID,
    body: ValidatePaymentBody,
    user_id: str = Depends(authenticated_user),
):
    # Read the previous state so a repeated validation request never sends a second ticket.
    previous = _run(ticketing_service.get_order_for_manager, user_id, str(event_id), str(order_id))
    previous_order = previous.get("order") or {}
    if previous_order.get("payment_provider") == "marzpay" and previous_order.get("payment_status") != "paid":
        raise HTTPException(
            status_code=409,
            detail="Cette commande est encaissée par MarzPay. Attends la confirmation automatique du prestataire.",
        )
    was_paid = previous_order.get("payment_status") == "paid"
    order = _run(
        ticketing_service.validate_payment,
        user_id, str(event_id), str(order_id),
        body.payment_reference, body.note,
    )
    result = {"order": order}
    source = str((previous.get("order") or {}).get("source") or order.get("source") or "")
    if source == "assistant":
        # The Assistant conversation remains its own private document channel.
        result["assistant_delivery"] = _deliver_ticket_to_assistant(user_id, str(event_id), str(order_id))
    result["email_delivery"] = _run(
        ticket_delivery_service.send_paid_order_email,
        user_id, str(event_id), str(order_id),
    )
    return result


@router.post("/events/{event_id}/orders/{order_id}/deliver-ticket")
def retry_ticket_delivery(
    event_id: UUID,
    order_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    """Retry the independent Commerce email delivery and, when applicable, Assistant publication."""
    payload = _run(ticketing_service.get_order_for_manager, user_id, str(event_id), str(order_id))
    order = payload.get("order") or {}
    if order.get("payment_status") != "paid":
        raise HTTPException(409, "Le billet ne peut être livré qu'après validation du paiement.")
    result = {
        "email_delivery": _run(
            ticket_delivery_service.send_paid_order_email,
            user_id, str(event_id), str(order_id),
        )
    }
    if order.get("source") == "assistant":
        result["assistant_delivery"] = _deliver_ticket_to_assistant(user_id, str(event_id), str(order_id))
    return result


@router.post("/events/{event_id}/orders/{order_id}/refund")
def refund_ticket_order(
    event_id: UUID,
    order_id: UUID,
    body: RefundOrderBody,
    user_id: str = Depends(authenticated_user),
):
    previous = _run(ticketing_service.get_order_for_manager, user_id, str(event_id), str(order_id))
    previous_order = previous.get("order") or {}
    if previous_order.get("payment_provider") == "marzpay":
        raise HTTPException(
            status_code=409,
            detail="Le remboursement automatique MarzPay n'est pas encore intégré. Ne marque pas cette commande comme remboursée avant le remboursement réel chez le prestataire.",
        )
    order = _run(
        ticketing_service.refund_order,
        user_id, str(event_id), str(order_id), body.reason,
    )
    return {"order": order}


@router.post("/events/{event_id}/orders/{order_id}/reject-payment")
def reject_order_payment(
    event_id: UUID,
    order_id: UUID,
    body: ValidatePaymentBody,
    user_id: str = Depends(authenticated_user),
):
    previous = _run(ticketing_service.get_order_for_manager, user_id, str(event_id), str(order_id))
    previous_order = previous.get("order") or {}
    if previous_order.get("payment_provider") == "marzpay":
        raise HTTPException(
            status_code=409,
            detail="Le statut d'une collecte MarzPay est géré automatiquement par le prestataire.",
        )
    return {"order": _run(
        ticketing_service.reject_payment, user_id, str(event_id), str(order_id), body.note
    )}


@router.get("/events/{event_id}/orders/{order_id}/tickets.pdf")
def download_manager_tickets(
    event_id: UUID,
    order_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    data = _run(ticketing_service.get_order_for_manager, user_id, str(event_id), str(order_id))
    from app.services.oria_commerce_ticket_pdf import build_ticket_pdf
    try:
        pdf_bytes, filename = build_ticket_pdf(data)
        if not pdf_bytes.startswith(b"%PDF-"):
            raise RuntimeError("Le générateur de billets n'a pas produit un PDF valide.")
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail="Les billets seront disponibles après validation du paiement.",
        ) from exc
    except Exception as exc:
        logger.exception("Manager ticket PDF generation failed (order_id=%s)", order_id)
        raise HTTPException(status_code=500, detail="Impossible de générer le billet PDF. Réessaie dans un instant.") from exc
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(pdf_bytes)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/events/{event_id}/check-in")
def checkin_ticket(
    event_id: UUID,
    body: CheckinBody,
    user_id: str = Depends(authenticated_user),
):
    return _run(ticketing_service.checkin, user_id, str(event_id), str(body.qr_token))


@public_router.get("/events/{slug}")
def get_public_event(slug: str):
    return {"event": _run(ticketing_service.get_public_event, slug)}


@public_router.post("/events/{slug}/orders", status_code=201)
def create_public_order(slug: str, body: PublicOrderBody):
    return _run(ticketing_service.create_public_order, slug, body.model_dump())


@public_router.post("/orders/payment-submission")
def submit_public_payment(body: PublicPaymentSubmissionBody):
    order = _run(
        ticketing_service.submit_public_payment,
        body.access_token,
        body.payer_name,
        body.payer_phone,
    )
    return {
        "order": order,
        "message": "Coordonnées du compte payeur transmises. Le vendeur vérifiera le transfert sur son compte Airtel Money ou Moov Money.",
    }


@public_router.get("/orders/{access_token}")
def get_public_order(access_token: str):
    return _run(ticketing_service.get_public_order, access_token)


@public_router.get("/orders/{access_token}/receipt.pdf")
def download_public_ticket_receipt(access_token: str, inline: bool = False):
    payload, document_number = _run(
        operations_service.get_public_document_pdf,
        access_token,
    )
    if not payload.startswith(b"%PDF-"):
        raise HTTPException(status_code=500, detail="Le reçu PDF généré est invalide.")
    disposition = "inline" if inline else "attachment"
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{document_number}.pdf"',
            "Content-Length": str(len(payload)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@public_router.get("/orders/{access_token}/tickets.pdf")
def download_public_tickets(access_token: str, inline: bool = False):
    data = _run(ticketing_service.get_public_order, access_token)
    from app.services.oria_commerce_ticket_pdf import build_ticket_pdf
    try:
        pdf_bytes, filename = build_ticket_pdf(data)
        if not pdf_bytes.startswith(b"%PDF-"):
            raise RuntimeError("Le générateur de billets n'a pas produit un PDF valide.")
    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail="Les billets seront disponibles après validation du paiement.",
        ) from exc
    except Exception as exc:
        logger.exception("Ticket PDF generation failed (order_token_hash=%s)", _safe_token_log(access_token))
        raise HTTPException(status_code=500, detail="Impossible de générer le billet PDF. Réessaie dans un instant.") from exc
    disposition = "inline" if inline else "attachment"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "Content-Length": str(len(pdf_bytes)),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


class StartMarzPayBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    access_token: str = Field(min_length=32, max_length=256)


def _deliver_marzpay_order_if_needed(result: dict) -> dict | None:
    if result.get("status") != "paid":
        return None
    owner_user_id = result.get("owner_user_id")
    event_id = result.get("event_id")
    order_id = result.get("order_id")
    if not owner_user_id or not event_id or not order_id:
        return None
    try:
        return ticket_delivery_service.send_paid_order_email(
            str(owner_user_id), str(event_id), str(order_id)
        )
    except Exception:
        logger.exception("MarzPay ticket email delivery failed (order_id=%s)", order_id)
        return {"status": "failed", "detail": "Les billets sont confirmés ; la livraison e-mail pourra être relancée."}


@public_router.post("/orders/marzpay/collect")
def start_public_marzpay_collection(body: StartMarzPayBody):
    """Start (or safely resume) the MarzPay collection attached to a public order."""
    attempt = _run(ticketing_service.create_marzpay_attempt, body.access_token)
    attempt_status = str(attempt.get("status") or "")
    if attempt_status == "already_paid":
        return {"status": "paid", "order": attempt}

    existing_transaction = attempt.get("provider_transaction_uuid")
    if existing_transaction and attempt_status in {"pending", "processing", "completed", "sandbox"}:
        return {
            "status": attempt_status,
            "provider_reference": attempt.get("provider_reference"),
            "provider_transaction_uuid": existing_transaction,
            "message": "Une demande de paiement existe déjà pour cette commande.",
        }

    try:
        provider_result = marzpay_client.collect_money(
            amount=int(attempt["amount"]),
            phone_number=str(attempt["payer_phone"]),
            reference=str(attempt["provider_reference"]),
            order_id=str(attempt["order_id"]),
            order_reference=str(attempt["order_reference"]),
            event_title=str(attempt.get("event_title") or "Événement ORIA"),
        )
    except MarzPayError as exc:
        uncertain = exc.code in {"MARZPAY_INITIATION_UNKNOWN", "DUPLICATE_REFERENCE"}
        reconciled = None
        if uncertain:
            try:
                reconciled = marzpay_client.find_transaction_by_reference(str(attempt["provider_reference"]))
            except MarzPayError:
                reconciled = None
        if reconciled is None:
            _run(
                ticketing_service.update_marzpay_attempt,
                str(attempt["provider_reference"]),
                None,
                "initiation_unknown" if uncertain else "failed",
                failure_code=exc.code,
                failure_message=str(exc),
            )
            if uncertain:
                return {
                    "status": "initiation_unknown",
                    "provider_reference": attempt.get("provider_reference"),
                    "message": "La demande a peut-être été reçue par MarzPay. Vérifie ton téléphone ou actualise le statut avant toute nouvelle tentative.",
                }
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        provider_result = reconciled

    transaction = provider_result["transaction"]
    collection = provider_result.get("collection") if isinstance(provider_result.get("collection"), dict) else {}
    amount_data = collection.get("amount") if isinstance(collection.get("amount"), dict) else {}
    charge_data = collection.get("charge") if isinstance(collection.get("charge"), dict) else {}
    net_data = collection.get("net_amount") if isinstance(collection.get("net_amount"), dict) else {}
    provider_status = str(transaction.get("status") or "processing").lower()
    if provider_status not in {"pending", "processing", "completed", "failed", "cancelled", "sandbox"}:
        provider_status = "initiation_unknown"

    if provider_status != "completed":
        _run(
            ticketing_service.update_marzpay_attempt,
            str(attempt["provider_reference"]),
            str(transaction.get("uuid") or "") or None,
            provider_status,
            provider_network=collection.get("provider"),
            provider_mode=provider_result.get("mode"),
            charge_amount=charge_data.get("raw"),
            net_amount=net_data.get("raw"),
        )

    if provider_status == "completed":
        envelope = {**provider_result, "event_type": "collection.completed"}
        payload_hash = hashlib.sha256(
            json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        processed = _run(ticketing_service.process_marzpay_event, envelope, payload_hash)
        delivery = _deliver_marzpay_order_if_needed(processed)
        return {"status": processed.get("status"), "payment": transaction, "email_delivery": delivery}

    if provider_status in {"failed", "cancelled"}:
        envelope = {**provider_result, "event_type": f"collection.{provider_status}"}
        payload_hash = hashlib.sha256(
            json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        processed = _run(ticketing_service.process_marzpay_event, envelope, payload_hash)
        return {"status": processed.get("status"), "payment": transaction}

    return {
        "status": provider_status,
        "provider_reference": attempt.get("provider_reference"),
        "provider_transaction_uuid": transaction.get("uuid"),
        "provider_mode": provider_result.get("mode"),
        "message": (
            "Une demande Airtel Money a été envoyée sur ton téléphone. Valide-la dans ton application."
            if provider_status in {"pending", "processing"}
            else "MarzPay est en mode test. Aucun paiement réel ni billet définitif n'a été émis."
            if provider_status == "sandbox"
            else "Le statut du paiement doit être vérifié avant de continuer."
        ),
    }


@public_router.get("/orders/{access_token}/marzpay-status")
def refresh_public_marzpay_status(access_token: str):
    """Refresh a pending public collection against MarzPay's transaction endpoint."""
    payload = _run(ticketing_service.get_public_order, access_token)
    order = payload.get("order") or {}
    if order.get("payment_status") == "paid":
        return {"status": "paid", "order": order, "tickets": payload.get("tickets") or []}

    if order.get("payment_provider") != "marzpay":
        raise HTTPException(status_code=409, detail="Cette commande n'utilise pas MarzPay.")

    attempt = payload.get("payment_attempt") or {}
    transaction_uuid = attempt.get("provider_transaction_uuid") or order.get("provider_transaction_uuid")
    attempt_status = str(attempt.get("status") or order.get("provider_status") or "initiating")
    provider_reference = attempt.get("provider_reference") or order.get("provider_reference")
    if not transaction_uuid and provider_reference:
        try:
            reconciled = marzpay_client.find_transaction_by_reference(str(provider_reference))
        except MarzPayError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        if reconciled:
            envelope = reconciled
            transaction_uuid = (envelope.get("transaction") or {}).get("uuid")
        else:
            return {
                "status": attempt_status,
                "order": order,
                "message": "La demande est enregistrée. MarzPay n'a pas encore publié de transaction associée ; réessaie l'actualisation dans quelques instants.",
            }
    else:
        if not transaction_uuid:
            return {"status": attempt_status, "order": order}
        try:
            envelope = marzpay_client.get_transaction(str(transaction_uuid))
        except MarzPayError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    transaction = envelope["transaction"]
    provider_status = str(transaction.get("status") or "processing").lower()
    if provider_status in {"pending", "processing", "sandbox"}:
        _run(
            ticketing_service.update_marzpay_attempt,
            str(attempt.get("provider_reference") or order.get("provider_reference")),
            str(transaction_uuid),
            provider_status,
            provider_network=(envelope.get("collection") or {}).get("provider")
                if isinstance(envelope.get("collection"), dict) else None,
            provider_mode=(envelope.get("collection") or {}).get("mode")
                if isinstance(envelope.get("collection"), dict) else None,
        )
        return {"status": provider_status, "order": order, "payment": transaction}

    event_type = {
        "completed": "collection.completed",
        "failed": "collection.failed",
        "cancelled": "collection.cancelled",
    }.get(provider_status)
    if not event_type:
        return {"status": provider_status, "order": order, "payment": transaction}

    envelope["event_type"] = event_type
    payload_hash = hashlib.sha256(
        json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    processed = _run(ticketing_service.process_marzpay_event, envelope, payload_hash)
    delivery = _deliver_marzpay_order_if_needed(processed)
    refreshed = _run(ticketing_service.get_public_order, access_token)
    return {
        "status": processed.get("status"),
        "order": refreshed.get("order"),
        "tickets": refreshed.get("tickets") or [],
        "email_delivery": delivery,
    }


@public_router.post("/marzpay/webhook")
async def receive_marzpay_webhook(
    request: Request,
    x_marzpay_timestamp: str | None = Header(default=None, alias="X-MarzPay-Timestamp"),
    x_marzpay_signature: str | None = Header(default=None, alias="X-MarzPay-Signature"),
):
    """Receive only signed MarzPay collection outcomes; no buyer-supplied paid flag is trusted."""
    raw_body = await request.body()
    try:
        valid_signature = marzpay_client.verify_webhook(
            raw_body=raw_body,
            timestamp=x_marzpay_timestamp or "",
            signature=x_marzpay_signature or "",
        )
    except MarzPayError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if not valid_signature:
        raise HTTPException(status_code=401, detail="Signature du webhook MarzPay invalide.")

    try:
        envelope = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Corps du webhook MarzPay invalide.") from exc
    if not isinstance(envelope, dict):
        raise HTTPException(status_code=400, detail="Format du webhook MarzPay invalide.")

    payload_hash = hashlib.sha256(raw_body).hexdigest()
    processed = _run(ticketing_service.process_marzpay_event, envelope, payload_hash)
    delivery = _deliver_marzpay_order_if_needed(processed)
    # Acknowledge only after the durable database operation has succeeded.
    return {"received": True, "status": processed.get("status"), "email_delivery": delivery}
