"""Authenticated ORIA Commerce CRM endpoints; independent from Collaboratif."""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.supabase import supabase
from app.services.oria_commerce_service import (
    CommerceAuthenticationError,
    CommerceError,
    verify_supabase_access_token,
)
from app.services.oria_commerce_customers_service import OriaCommerceCustomerService


router = APIRouter(prefix="/commerce", tags=["ORIA Commerce CRM"])
customer_service = OriaCommerceCustomerService(supabase)


def authenticated_user(
    authorization: str | None = Header(default=None, alias="authorization"),
) -> str:
    try:
        return verify_supabase_access_token(supabase, authorization)
    except CommerceAuthenticationError as exc:
        raise HTTPException(
            status_code=401,
            detail="Authentification Supabase requise ou invalide.",
        ) from exc


def _run(call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except CommerceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


Channel = Literal[
    "manual", "web", "whatsapp", "instagram", "tiktok",
    "phone", "email", "in_person", "other",
]


class CreateCustomerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(min_length=1, max_length=160)
    company_name: str | None = Field(default=None, max_length=180)
    notes: str | None = Field(default=None, max_length=4000)
    source_channel: Channel = "manual"


class UpdateCustomerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    company_name: str | None = Field(default=None, max_length=180)
    notes: str | None = Field(default=None, max_length=4000)
    status: Literal["lead", "customer", "inactive", "archived"] | None = None


class AddCustomerIdentityBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Channel
    identity_type: Literal["email", "phone", "handle", "external_id"]
    value: str = Field(min_length=1, max_length=320)
    is_primary: bool = False


class UpdateCustomerIdentityBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Channel
    identity_type: Literal["email", "phone", "handle", "external_id"]
    value: str = Field(min_length=1, max_length=320)
    is_primary: bool = False


class CreateCustomerActivityBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    activity_type: Literal["note", "call", "email", "message", "meeting", "request", "other"]
    channel: Channel | None = None
    direction: Literal["inbound", "outbound", "internal"] = "internal"
    subject: str | None = Field(default=None, max_length=180)
    content: str | None = Field(default=None, max_length=6000)
    occurred_at: datetime | None = None

    @field_validator("occurred_at")
    @classmethod
    def require_timezone_for_explicit_activity_time(cls, value: datetime | None) -> datetime | None:
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("occurred_at doit inclure un fuseau horaire explicite.")
        return value


@router.post("/businesses/{business_id}/customers", status_code=201)
def create_customer(
    business_id: UUID,
    body: CreateCustomerBody,
    user_id: str = Depends(authenticated_user),
):
    customer = _run(
        customer_service.create_customer,
        user_id,
        str(business_id),
        body.model_dump(),
    )
    return {"customer": customer}


@router.get("/businesses/{business_id}/customers")
def list_customers(
    business_id: UUID,
    search: str | None = Query(default=None, max_length=120),
    status: Literal["lead", "customer", "inactive", "archived"] | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    user_id: str = Depends(authenticated_user),
):
    customers = _run(
        customer_service.list_customers,
        user_id,
        str(business_id),
        search=search,
        status=status,
        limit=limit,
        offset=offset,
    )
    return {"customers": customers, "limit": limit, "offset": offset}


@router.get("/businesses/{business_id}/customers/{customer_id}")
def get_customer(
    business_id: UUID,
    customer_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    return _run(
        customer_service.get_customer,
        user_id,
        str(business_id),
        str(customer_id),
    )


@router.patch("/businesses/{business_id}/customers/{customer_id}")
def update_customer(
    business_id: UUID,
    customer_id: UUID,
    body: UpdateCustomerBody,
    user_id: str = Depends(authenticated_user),
):
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(status_code=422, detail="Indiquez au moins un champ à modifier.")
    customer = _run(
        customer_service.update_customer,
        user_id,
        str(business_id),
        str(customer_id),
        fields,
    )
    return {"customer": customer}


@router.post(
    "/businesses/{business_id}/customers/{customer_id}/identities",
    status_code=201,
)
def add_customer_identity(
    business_id: UUID,
    customer_id: UUID,
    body: AddCustomerIdentityBody,
    user_id: str = Depends(authenticated_user),
):
    identity = _run(
        customer_service.add_identity,
        user_id,
        str(business_id),
        str(customer_id),
        channel=body.channel,
        identity_type=body.identity_type,
        value=body.value,
        is_primary=body.is_primary,
    )
    return {"identity": identity}


@router.patch("/businesses/{business_id}/customers/{customer_id}/identities/{identity_id}")
def update_customer_identity(
    business_id: UUID,
    customer_id: UUID,
    identity_id: UUID,
    body: UpdateCustomerIdentityBody,
    user_id: str = Depends(authenticated_user),
):
    identity = _run(
        customer_service.update_identity,
        user_id, str(business_id), str(customer_id), str(identity_id),
        channel=body.channel, identity_type=body.identity_type,
        value=body.value, is_primary=body.is_primary,
    )
    return {"identity": identity}


@router.delete("/businesses/{business_id}/customers/{customer_id}/identities/{identity_id}")
def delete_customer_identity(
    business_id: UUID,
    customer_id: UUID,
    identity_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    result = _run(
        customer_service.delete_identity,
        user_id, str(business_id), str(customer_id), str(identity_id),
    )
    return {"success": True, "identity": result}


@router.get("/businesses/{business_id}/customers/{customer_id}/activities")
def list_customer_activities(
    business_id: UUID,
    customer_id: UUID,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    user_id: str = Depends(authenticated_user),
):
    activities = _run(
        customer_service.list_activities,
        user_id,
        str(business_id),
        str(customer_id),
        limit=limit,
        offset=offset,
    )
    return {"activities": activities, "limit": limit, "offset": offset}


@router.post(
    "/businesses/{business_id}/customers/{customer_id}/activities",
    status_code=201,
)
def create_customer_activity(
    business_id: UUID,
    customer_id: UUID,
    body: CreateCustomerActivityBody,
    user_id: str = Depends(authenticated_user),
):
    activity = _run(
        customer_service.create_activity,
        user_id,
        str(business_id),
        str(customer_id),
        body.model_dump(),
    )
    return {"activity": activity}
