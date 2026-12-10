"""Dedicated Chariow checkout and signed-sale settlement for the Oria Code wallet.

The fixed offer prices/credit quantities live beside the Chat add-on catalog in
app.config.payments. Chariow product IDs live in payment_service, alongside the
Chat product map. No environment JSON or client-provided commercial values are
used to determine a recharge.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException

_CODE_OFFER_LABELS = {
    "decouverte": "Oria Code Découverte",
    "builder": "Oria Code Builder",
    "pro": "Oria Code Pro",
    "studio": "Oria Code Studio",
    "business": "Oria Code Business",
}
_CODE_OFFER_ID = re.compile(r"^[a-z][a-z0-9_-]{2,31}$", re.ASCII)
_CHARIOW_PRODUCT_ID = re.compile(r"^prd_[A-Za-z0-9_-]{4,80}$", re.ASCII)
MAX_CREDITS_PER_TOPUP = 10_000_000


def load_code_topup_offers() -> list[dict[str, Any]]:
    """Build the Code catalog from the same two-map pattern as Chat add-ons."""
    from app.config.payments import ORIA_CODE_ADDON_PACKS
    from app.services.payment_service import CHARIOW_CODE_PRODUCTS, CHARIOW_PRODUCTS

    if set(ORIA_CODE_ADDON_PACKS) != set(_CODE_OFFER_LABELS):
        raise ValueError("Le catalogue commercial Oria Code est incomplet ou contient une offre inconnue.")

    legacy_product_ids = {str(value).strip() for value in CHARIOW_PRODUCTS.values() if value}
    provider_ids: set[str] = set()
    offers: list[dict[str, Any]] = []
    for offer_id, commercial in ORIA_CODE_ADDON_PACKS.items():
        if not isinstance(offer_id, str) or not _CODE_OFFER_ID.fullmatch(offer_id):
            raise ValueError("Identifiant d'offre Oria Code invalide.")
        if not isinstance(commercial, dict) or set(commercial) != {"price", "credits"}:
            raise ValueError("Chaque offre Oria Code doit contenir price et credits.")
        amount = commercial.get("price")
        credits = commercial.get("credits")
        if type(amount) is not int or amount < 2000 or amount > 100_000_000:
            raise ValueError("Chaque recharge Oria Code doit coûter au minimum 2 000 FCFA.")
        if type(credits) is not int or not 1 <= credits <= MAX_CREDITS_PER_TOPUP:
            raise ValueError("Quantité de crédits Oria Code invalide.")

        product_key = f"oria_code_{offer_id}"
        product_id = CHARIOW_CODE_PRODUCTS.get(product_key)
        if not isinstance(product_id, str) or not _CHARIOW_PRODUCT_ID.fullmatch(product_id):
            raise ValueError(f"Identifiant Chariow manquant ou invalide pour {product_key}.")
        if product_id in provider_ids or product_id in legacy_product_ids:
            raise ValueError("Un produit Chariow Code ne peut pas être partagé avec une autre offre.")
        provider_ids.add(product_id)
        offers.append({
            "id": offer_id,
            "label": _CODE_OFFER_LABELS[offer_id],
            "amount_xaf": amount,
            "credits": credits,
            "chariow_product_id": product_id,
            "product_key": product_key,
        })

    if len(offers) != len(_CODE_OFFER_LABELS) or set(CHARIOW_CODE_PRODUCTS) != {
        f"oria_code_{offer_id}" for offer_id in _CODE_OFFER_LABELS
    }:
        raise ValueError("Le catalogue des produits Chariow Oria Code est incomplet ou contient une offre inconnue.")
    return offers


def is_oria_code_topup_payment(payment_transaction: Any) -> bool:
    if not isinstance(payment_transaction, dict):
        return False
    metadata = payment_transaction.get("metadata")
    if not isinstance(metadata, dict):
        return False
    marker = metadata.get("oria_code_topup")
    return (
        payment_transaction.get("payment_type") == "addon"
        and isinstance(marker, dict)
        and marker.get("wallet_target") == "oria_code"
    )


def _decimal_amount(raw: Any) -> tuple[Decimal, str | None]:
    currency = None
    if isinstance(raw, dict):
        currency = str(raw.get("currency") or "").strip().upper() or None
        raw = raw.get("value")
    if raw is None or isinstance(raw, bool):
        raise HTTPException(409, "Montant Chariow absent pour la recharge Oria Code.")
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise HTTPException(409, "Montant Chariow invalide pour la recharge Oria Code.") from None
    if not value.is_finite() or value < 0:
        raise HTTPException(409, "Montant Chariow invalide pour la recharge Oria Code.")
    return value, currency


def finalize_oria_code_topup_payment(
    *,
    supabase_client: Any,
    payment_transaction: dict[str, Any],
    updated_payment_transaction: dict[str, Any],
    event: dict[str, Any],
    success: bool,
) -> dict[str, Any]:
    """Credit the dedicated Code wallet only after a signed, matching paid sale."""
    if not is_oria_code_topup_payment(payment_transaction):
        raise HTTPException(400, "Cette transaction n'est pas une recharge Oria Code.")
    metadata = payment_transaction.get("metadata") or {}
    marker = metadata.get("oria_code_topup") or {}
    user_id = str(payment_transaction.get("user_id") or "")
    reference = str(payment_transaction.get("reference") or "")
    product_key = str(marker.get("product_key") or "")
    offer_id = str(marker.get("offer_id") or "")
    amount_expected = marker.get("amount_xaf")
    credits_expected = payment_transaction.get("credits")

    if not user_id or not reference or not product_key or not offer_id:
        raise HTTPException(409, "Métadonnées de recharge Oria Code incomplètes.")
    if str(payment_transaction.get("addon_id") or "") != product_key:
        raise HTTPException(409, "Le produit de la transaction Oria Code est incohérent.")

    if not success:
        return {
            "success": True, "processed": False,
            "status": updated_payment_transaction.get("status"),
            "wallet_target": "oria_code",
            "message": "Paiement non confirmé : aucun crédit Oria Code attribué.",
        }

    if str(event.get("reference") or "") != reference:
        raise HTTPException(409, "La référence signée Chariow ne correspond pas à la transaction Oria Code.")
    if str(event.get("product_id") or "") != product_key:
        raise HTTPException(409, "Le produit signé Chariow ne correspond pas à l'offre Oria Code.")
    event_metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
    sale_metadata = event_metadata.get("sale_custom_metadata") if isinstance(event_metadata.get("sale_custom_metadata"), dict) else {}
    if (str(sale_metadata.get("oria_code_wallet") or "") != "true"
            or str(sale_metadata.get("oria_code_offer_id") or "") != offer_id):
        raise HTTPException(409, "Les métadonnées signées Chariow ne confirment pas la recharge Oria Code.")

    amount_received, currency = _decimal_amount(event.get("amount"))
    if currency and currency != "XAF":
        raise HTTPException(409, "La devise du paiement Oria Code doit être XAF.")
    try:
        expected_decimal = Decimal(str(amount_expected))
        credits = int(credits_expected)
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(409, "Configuration de recharge Oria Code invalide.") from None
    if amount_received != expected_decimal:
        raise HTTPException(409, "Le montant payé ne correspond pas à l'offre Oria Code enregistrée.")
    if credits <= 0 or credits > MAX_CREDITS_PER_TOPUP:
        raise HTTPException(409, "La quantité de crédits de la transaction Oria Code est invalide.")

    if str(updated_payment_transaction.get("status") or "").lower() != "paid":
        raise HTTPException(500, "Le paiement a été confirmé mais son statut Supabase n'est pas paid.")
    if not updated_payment_transaction.get("paid_at"):
        raise HTTPException(500, "Le paiement a été confirmé mais paid_at est absent.")

    try:
        response = supabase_client.rpc("oria_code_wallet_admin_credit", {
            "p_user_id": user_id,
            "p_amount": credits,
            "p_reference_id": reference,
            "p_metadata": {
                "source": "chariow_pulse",
                "payment_reference": reference,
                "offer_id": offer_id,
                "amount_xaf": int(expected_decimal),
                "provider_transaction_id": event.get("provider_transaction_id"),
            },
        }).execute()
    except Exception as exc:
        raise HTTPException(503, "Paiement confirmé, mais le crédit Code reste à rapprocher automatiquement.") from exc

    data = response.get("data") if isinstance(response, dict) else getattr(response, "data", None)
    error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
    if error:
        raise HTTPException(503, "Paiement confirmé, mais le crédit Code reste à rapprocher automatiquement.")
    if isinstance(data, list):
        data = data[0] if data else None
    if not isinstance(data, dict) or not isinstance(data.get("wallet"), dict):
        raise HTTPException(503, "Supabase n'a pas confirmé le crédit du portefeuille Oria Code.")
    return {
        "success": True,
        "processed": not bool(data.get("duplicate")),
        "duplicate": bool(data.get("duplicate")),
        "wallet_target": "oria_code",
        "offer_id": offer_id,
        "credits_added": 0 if data.get("duplicate") else credits,
        "wallet": data["wallet"],
        "reference_id": reference,
    }
