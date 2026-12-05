"""ORIA Activity universal operations, payments and commercial receipts API."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from io import BytesIO
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.supabase import supabase
from app.services.oria_commerce_service import (
    CommerceAuthenticationError,
    CommerceError,
    verify_supabase_access_token,
)
from app.services.oria_commerce_operations_service import OriaCommerceOperationsService
from app.services.oria_commerce_document_delivery_service import OriaCommerceDocumentDeliveryService

router = APIRouter(prefix="/commerce", tags=["ORIA Activity operations and payments"])
operations_service = OriaCommerceOperationsService(supabase)
document_delivery_service = OriaCommerceDocumentDeliveryService(supabase, operations_service)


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


class OperationItemBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    catalog_item_id: UUID | None = None
    item_type: Literal["product", "service", "rental", "ticket", "other"] = "other"
    name: str = Field(min_length=1, max_length=180)
    description: str | None = Field(default=None, max_length=2000)
    quantity: Decimal = Field(default=Decimal("1"), gt=0, le=1_000_000)
    unit_price: int = Field(default=0, ge=0, le=9_000_000_000_000_000)
    attributes: dict[str, Any] = Field(default_factory=dict)


class CreateOperationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: UUID
    operation_type: Literal["sale", "rental", "service", "reservation", "ticketing", "other"]
    title: str = Field(min_length=1, max_length=180)
    description: str | None = Field(default=None, max_length=5000)
    status: Literal["draft", "confirmed", "in_progress", "completed", "cancelled"] = "confirmed"
    source: Literal["manual", "assistant", "ticketing"] = "manual"
    source_reference: str | None = Field(default=None, max_length=180)
    occurred_at: datetime | None = None
    due_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    items: list[OperationItemBody] = Field(min_length=1, max_length=50)

    @field_validator("occurred_at", "due_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("Les dates doivent inclure un fuseau horaire explicite.")
        return value


class UpdateOperationStatusBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["draft", "confirmed", "in_progress", "completed", "cancelled"]


class CreatePaymentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: Literal["payment", "refund"] = "payment"
    amount: int = Field(gt=0, le=9_000_000_000_000_000)
    payment_method: Literal[
        "airtel_money", "moov_money", "cash", "bank_transfer", "card", "cheque", "other"
    ]
    status: Literal["pending", "submitted"] = "pending"
    payment_reference: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=2000)
    parent_payment_id: UUID | None = None
    source: Literal["manual", "assistant", "ticketing"] = "manual"
    source_reference: str | None = Field(default=None, max_length=180)


class ConfirmPaymentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_reference: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=2000)

class SendReceiptEmailBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient_email: str | None = Field(default=None, max_length=320)



class RejectPaymentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=1000)


@router.get("/businesses/{business_id}/operations")
def list_operations(
    business_id: UUID,
    status: Literal["draft", "confirmed", "in_progress", "completed", "cancelled"] | None = None,
    customer_id: UUID | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    user_id: str = Depends(authenticated_user),
):
    items = _run(
        operations_service.list_operations,
        user_id,
        str(business_id),
        status=status,
        customer_id=str(customer_id) if customer_id else None,
        limit=limit,
        offset=offset,
    )
    return {"operations": items, "limit": limit, "offset": offset}


@router.post("/businesses/{business_id}/operations", status_code=201)
def create_operation(
    business_id: UUID,
    body: CreateOperationBody,
    user_id: str = Depends(authenticated_user),
):
    operation = _run(
        operations_service.create_operation,
        user_id,
        str(business_id),
        body.model_dump(mode="json"),
    )
    return {"operation": operation}


@router.get("/businesses/{business_id}/operations/{operation_id}")
def get_operation(
    business_id: UUID,
    operation_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    operation = _run(
        operations_service.get_operation, user_id, str(business_id), str(operation_id)
    )
    return {"operation": operation}


@router.patch("/businesses/{business_id}/operations/{operation_id}/status")
def update_operation_status(
    business_id: UUID,
    operation_id: UUID,
    body: UpdateOperationStatusBody,
    user_id: str = Depends(authenticated_user),
):
    operation = _run(
        operations_service.update_operation_status,
        user_id,
        str(business_id),
        str(operation_id),
        body.status,
    )
    return {"operation": operation}


@router.get("/businesses/{business_id}/operations/{operation_id}/payments")
def list_operation_payments(
    business_id: UUID,
    operation_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    payments = _run(
        operations_service.list_payments, user_id, str(business_id), str(operation_id)
    )
    return {"payments": payments}


@router.post("/businesses/{business_id}/operations/{operation_id}/payments", status_code=201)
def create_operation_payment(
    business_id: UUID,
    operation_id: UUID,
    body: CreatePaymentBody,
    user_id: str = Depends(authenticated_user),
):
    payment = _run(
        operations_service.create_payment,
        user_id,
        str(business_id),
        str(operation_id),
        body.model_dump(mode="json"),
    )
    return {"payment": payment}


@router.post("/businesses/{business_id}/payments/{payment_id}/confirm")
def confirm_payment(
    business_id: UUID,
    payment_id: UUID,
    body: ConfirmPaymentBody,
    user_id: str = Depends(authenticated_user),
):
    result = _run(
        operations_service.confirm_payment,
        user_id,
        str(business_id),
        str(payment_id),
        payment_reference=body.payment_reference,
        note=body.note,
    )
    return {"payment": result}


@router.post("/businesses/{business_id}/payments/{payment_id}/reject")
def reject_payment(
    business_id: UUID,
    payment_id: UUID,
    body: RejectPaymentBody,
    user_id: str = Depends(authenticated_user),
):
    payment = _run(
        operations_service.reject_payment,
        user_id,
        str(business_id),
        str(payment_id),
        body.reason,
    )
    return {"payment": payment}


@router.get("/businesses/{business_id}/operations/{operation_id}/documents")
def list_operation_documents(
    business_id: UUID,
    operation_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    documents = _run(
        operations_service.list_documents, user_id, str(business_id), str(operation_id)
    )
    return {"documents": documents}


@router.post("/businesses/{business_id}/documents/{document_id}/send-email")
def send_commercial_receipt_email(
    business_id: UUID,
    document_id: UUID,
    body: SendReceiptEmailBody,
    user_id: str = Depends(authenticated_user),
):
    delivery = _run(
        document_delivery_service.send_receipt_email,
        user_id,
        str(business_id),
        str(document_id),
        body.recipient_email,
    )
    return {"delivery": delivery}


@router.get("/businesses/{business_id}/documents/{document_id}/pdf")
def download_commercial_document(
    business_id: UUID,
    document_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    payload, document_number = _run(
        operations_service.get_document_pdf,
        user_id,
        str(business_id),
        str(document_id),
    )
    filename = f"{document_number}.pdf"
    return StreamingResponse(
        BytesIO(payload),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/public/documents/{access_token}/pdf")
def download_public_commercial_document(access_token: str):
    payload, document_number = _run(
        operations_service.get_public_document_pdf,
        access_token,
    )
    filename = f"{document_number}.pdf"
    return StreamingResponse(
        BytesIO(payload),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
