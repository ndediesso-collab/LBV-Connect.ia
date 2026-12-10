"""Authenticated catalog and Chariow checkout for the separate Oria Code wallet."""
from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.supabase import supabase
from app.services.oria_code_wallet_payments import load_code_topup_offers
from app.services.payment_service import create_chariow_checkout, generate_payment_reference, get_country_phone_config

router = APIRouter(prefix="/oria-code/wallet", tags=["ORIA Code - Wallet Payments"])


def _authenticate_owner(user_id: str | None, authorization: str | None) -> tuple[str, Any]:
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
    authenticated_id = str(getattr(user, "id", "") or (user.get("id") if isinstance(user, dict) else ""))
    if not authenticated_id or authenticated_id != str(user_id):
        raise HTTPException(403, "La session ne correspond pas au compte transmis.")
    return authenticated_id, user


def _owner_headers(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> tuple[str, Any]:
    return _authenticate_owner(user_id, authorization)


class CodeWalletCheckoutPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offer_id: str = Field(min_length=3, max_length=32, pattern=r"^[a-z][a-z0-9_-]{2,31}$")


def _user_field(user: Any, metadata: dict[str, Any], *names: str) -> str:
    for name in names:
        value = getattr(user, name, None)
        if value:
            return str(value).strip()
    for name in names:
        value = metadata.get(name)
        if value:
            return str(value).strip()
    return ""


@router.get("/offers")
def list_code_wallet_topup_offers(_owner: tuple[str, Any] = Depends(_owner_headers)):
    try:
        offers = load_code_topup_offers()
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    return {
        "success": True,
        "minimum_amount_xaf": 2000,
        "configured": bool(offers),
        "offers": [
            {"id": item["id"], "label": item["label"], "amount_xaf": item["amount_xaf"], "credits": item["credits"], "currency": "XAF"}
            for item in offers
        ],
    }


@router.post("/checkout", status_code=201)
def create_code_wallet_checkout(
    payload: CodeWalletCheckoutPayload,
    owner: tuple[str, Any] = Depends(_owner_headers),
):
    user_id, user = owner
    try:
        offers = load_code_topup_offers()
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc
    offer = next((item for item in offers if item["id"] == payload.offer_id), None)
    if offer is None:
        raise HTTPException(404, "Cette offre de recharge Oria Code n'est pas disponible.")

    metadata = getattr(user, "user_metadata", None)
    if not isinstance(metadata, dict):
        metadata = {}
    email = str(getattr(user, "email", None) or "").strip()
    first_name = _user_field(user, metadata, "first_name", "firstname", "firstName", "prenom")
    last_name = _user_field(user, metadata, "last_name", "lastname", "lastName", "nom")
    phone = _user_field(user, metadata, "phone", "phone_number", "phoneNumber", "telephone")
    country_iso2 = _user_field(user, metadata, "country_iso2", "country").upper()
    if not email:
        raise HTTPException(400, "Aucune adresse e-mail n'est associée à votre compte Oria.")
    if not first_name or not last_name or not phone or not country_iso2:
        raise HTTPException(400, "Complète ton prénom, nom, téléphone et pays dans ton profil avant de recharger Oria Code.")
    get_country_phone_config(country_iso2)

    reference = generate_payment_reference()
    product_key = offer["product_key"]
    code_marker = {
        "wallet_target": "oria_code",
        "offer_id": offer["id"],
        "product_key": product_key,
        "amount_xaf": offer["amount_xaf"],
    }
    transaction_payload = {
        "user_id": user_id,
        "reference": reference,
        # Legacy payment_transactions uses payment_type=addon; the explicit
        # server-only metadata marker diverts the signed webhook to Code wallet.
        "payment_type": "addon",
        "pack_id": None,
        "addon_id": product_key,
        "provider": "chariow",
        "amount": offer["amount_xaf"],
        "currency": "XAF",
        "credits": offer["credits"],
        "status": "pending",
        "metadata": {
            "source": "oria_code_wallet",
            "endpoint": "/oria-code/wallet/checkout",
            "lbv_reference_id": reference,
            "lbv_user_id": user_id,
            "lbv_product_id": product_key,
            "oria_code_topup": code_marker,
        },
    }
    try:
        inserted = supabase.table("payment_transactions").insert(transaction_payload).execute()
    except Exception as exc:
        raise HTTPException(503, "Impossible de créer la commande de recharge Oria Code.") from exc
    rows = getattr(inserted, "data", None) if not isinstance(inserted, dict) else inserted.get("data")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise HTTPException(503, "Supabase n'a pas confirmé la commande de recharge Oria Code.")
    transaction = rows[0]
    reference = str(transaction.get("reference") or "").strip()
    if not reference:
        raise HTTPException(503, "La référence de recharge Oria Code est absente.")

    try:
        checkout = create_chariow_checkout(
            product_id=product_key,
            reference_id=reference,
            email=email,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            country_iso2=country_iso2,
            chariow_product_id_override=offer["chariow_product_id"],
            extra_custom_metadata={
                "oria_code_wallet": "true",
                "oria_code_offer_id": offer["id"],
                "oria_code_credits": str(offer["credits"]),
            },
        )
    except Exception:
        # A failed provider call must never credit a wallet. Mark the local
        # pending transaction terminal so a retry creates a fresh reference.
        try:
            old = transaction.get("metadata") if isinstance(transaction.get("metadata"), dict) else {}
            supabase.table("payment_transactions").update({
                "status": "failed",
                "metadata": {**old, "checkout_failed": True},
            }).eq("reference", reference).eq("status", "pending").execute()
        except Exception:
            pass
        raise

    checkout_url = checkout.get("checkout_url") if isinstance(checkout, dict) else None
    if not isinstance(checkout_url, str) or not checkout_url.startswith("https://"):
        raise HTTPException(502, "Chariow n'a pas retourné de lien de paiement sécurisé.")
    try:
        existing = transaction.get("metadata") if isinstance(transaction.get("metadata"), dict) else {}
        supabase.table("payment_transactions").update({
            "metadata": {**existing, "checkout_url": checkout_url},
        }).eq("reference", reference).eq("status", "pending").execute()
    except Exception:
        # The provider checkout exists; returning the URL is still useful.
        pass
    return {
        "success": True,
        "reference": reference,
        "checkout_url": checkout_url,
        "offer": {"id": offer["id"], "label": offer["label"], "amount_xaf": offer["amount_xaf"], "credits": offer["credits"]},
    }
