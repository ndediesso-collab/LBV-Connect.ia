"""Authenticated ORIA Activity catalog endpoints."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_commerce_service import (
    CommerceAuthenticationError,
    CommerceError,
    verify_supabase_access_token,
)
from app.services.oria_commerce_catalog_service import (
    MAX_IMAGE_BYTES,
    OriaCommerceCatalogService,
)

router = APIRouter(prefix="/commerce", tags=["ORIA Activity catalog"])
catalog_service = OriaCommerceCatalogService(supabase)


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


class CatalogItemBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_type: str | None = Field(default=None, min_length=1, max_length=20)
    name: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=5000)
    category: str | None = Field(default=None, max_length=100)
    price_mode: str | None = Field(default=None, max_length=20)
    price_amount: int | None = Field(default=None, ge=0, le=9_000_000_000_000_000)
    price_unit: str | None = Field(default=None, max_length=40)
    availability_status: str | None = Field(default=None, max_length=30)
    quantity_available: int | None = Field(default=None, ge=0, le=2_000_000_000)
    availability_note: str | None = Field(default=None, max_length=1000)
    availability_from: str | None = None
    availability_until: str | None = None
    conditions: str | None = Field(default=None, max_length=3000)
    attributes: dict[str, Any] | None = None
    is_published: bool | None = None


class CatalogMediaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alt_text: str = Field(default="", max_length=240)


@router.get("/businesses/{business_id}/catalog/items")
def list_catalog_items(
    business_id: UUID,
    include_archived: bool = Query(default=False),
    user_id: str = Depends(authenticated_user),
):
    items = _run(catalog_service.list_items, user_id, str(business_id), include_archived=include_archived)
    return {"items": items}


@router.post("/businesses/{business_id}/catalog/items", status_code=201)
def create_catalog_item(
    business_id: UUID,
    body: CatalogItemBody,
    user_id: str = Depends(authenticated_user),
):
    item = _run(catalog_service.create_item, user_id, str(business_id), body.model_dump(exclude_unset=True))
    return {"item": item}


@router.patch("/businesses/{business_id}/catalog/items/{item_id}")
def update_catalog_item(
    business_id: UUID,
    item_id: UUID,
    body: CatalogItemBody,
    user_id: str = Depends(authenticated_user),
):
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(422, "Indique au moins une modification.")
    item = _run(catalog_service.update_item, user_id, str(business_id), str(item_id), fields)
    return {"item": item}


@router.delete("/businesses/{business_id}/catalog/items/{item_id}")
def archive_catalog_item(
    business_id: UUID,
    item_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    return _run(catalog_service.archive_item, user_id, str(business_id), str(item_id))


@router.post("/businesses/{business_id}/catalog/items/{item_id}/verify")
def verify_catalog_item(
    business_id: UUID,
    item_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    item = _run(catalog_service.verify_item, user_id, str(business_id), str(item_id))
    return {"item": item}


@router.post("/businesses/{business_id}/catalog/items/{item_id}/media", status_code=201)
async def upload_catalog_media(
    business_id: UUID,
    item_id: UUID,
    request: Request,
    alt_text: str = Query(default="", max_length=240),
    user_id: str = Depends(authenticated_user),
):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_IMAGE_BYTES:
            raise HTTPException(413, "Une photo ne peut pas dépasser 5 Mo.")
        chunks.append(chunk)
    media = _run(
        catalog_service.upload_media,
        user_id,
        str(business_id),
        str(item_id),
        b"".join(chunks),
        content_type,
        alt_text,
    )
    return {"media": media}


@router.delete("/businesses/{business_id}/catalog/media/{media_id}")
def delete_catalog_media(
    business_id: UUID,
    media_id: UUID,
    user_id: str = Depends(authenticated_user),
):
    return _run(catalog_service.delete_media, user_id, str(business_id), str(media_id))
