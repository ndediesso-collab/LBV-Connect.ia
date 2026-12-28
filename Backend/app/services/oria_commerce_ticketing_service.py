"""ORIA Commerce C3 ticketing service.

One transaction engine serves dashboard sales, public checkout and future assistant sales.
Payments are manually verified in this MVP; no provider API is called here.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import unicodedata
from datetime import datetime
from typing import Any, Mapping
from urllib.parse import quote
from uuid import UUID, uuid4

from app.services.oria_commerce_service import CommerceError


PAYMENT_METHODS = {"airtel_money", "moov_money", "cash", "other"}
ONLINE_PAYMENT_METHODS = {"airtel_money", "moov_money"}
TICKET_BANNER_BUCKET = "oria-commerce-ticket-banners"


def _uuid(value: object, field: str) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise CommerceError(422, f"Identifiant {field} invalide.") from exc


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise CommerceError(422, "Les dates doivent inclure un fuseau horaire.")
        return value.isoformat()
    return str(value)


def _slug(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_value).strip("-")
    slug = slug[:72].strip("-") or "evenement"
    return f"{slug}-{secrets.token_hex(4)}"


def _token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(32)
    return raw, hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _hash_token(value: str) -> str:
    if not value or len(value) > 256:
        raise CommerceError(422, "Lien de commande invalide.")
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class OriaCommerceTicketingService:
    """Business-scoped ticketing through private SECURITY DEFINER RPCs."""

    def __init__(self, supabase_service_client: Any):
        self.client = supabase_service_client

    def _rpc(self, name: str, params: dict[str, Any]) -> Any:
        try:
            response = self.client.rpc(name, params).execute()
            data = getattr(response, "data", None)
        except Exception as exc:
            code = str(getattr(exc, "code", ""))
            if code == "42501":
                raise CommerceError(403, "Accès refusé à cette entreprise ou opération.") from exc
            if code in {"P0002", "23503"}:
                raise CommerceError(404, "Ressource de billetterie introuvable.") from exc
            if code in {"23505", "55000"}:
                raise CommerceError(409, "Cette opération est en conflit avec l'état actuel de la vente.") from exc
            if code in {"22023", "22001", "23502", "23514"}:
                raise CommerceError(422, "Les informations de billetterie fournies sont invalides.") from exc
            raise CommerceError(503, "Le service de billetterie est temporairement indisponible.") from exc
        if data is None:
            raise CommerceError(503, "Réponse Supabase invalide pour la billetterie.")
        return data

    def _object(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        data = self._rpc(name, params)
        if isinstance(data, list) and len(data) == 1:
            data = data[0]
        if not isinstance(data, dict):
            raise CommerceError(503, "Réponse objet de billetterie invalide.")
        return data

    def _list(self, name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = self._rpc(name, params)
        if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
            raise CommerceError(503, "Réponse de liste de billetterie invalide.")
        return data

    def _with_banner_url(self, event: dict[str, Any]) -> dict[str, Any]:
        path = str(event.get("banner_storage_path") or "").strip()
        if not path:
            event["banner_url"] = None
            return event
        try:
            value = self.client.storage.from_(TICKET_BANNER_BUCKET).get_public_url(path)
            if isinstance(value, dict):
                nested = value.get("data") if isinstance(value.get("data"), dict) else {}
                value = value.get("publicUrl") or value.get("public_url") or nested.get("publicUrl")
            event["banner_url"] = str(value) if value else None
        except Exception:
            event["banner_url"] = None
        return event

    def create_event(self, user_id: str, business_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        title = str(fields.get("title", "")).strip()
        if not title:
            raise CommerceError(422, "Le nom de l'événement est obligatoire.")
        return self._object("oria_commerce_event_create_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_slug": _slug(title),
            "p_title": title,
            "p_description": fields.get("description") or None,
            "p_venue": str(fields.get("venue", "")).strip(),
            "p_starts_at": _iso(fields.get("starts_at")),
            "p_ends_at": _iso(fields.get("ends_at")),
            "p_sales_open_at": _iso(fields.get("sales_open_at")),
            "p_sales_close_at": _iso(fields.get("sales_close_at")),
            "p_airtel_money_number": fields.get("airtel_money_number") or None,
            "p_moov_money_number": fields.get("moov_money_number") or None,
            "p_payment_instructions": fields.get("payment_instructions") or None,
        })

    def get_event(self, user_id: str, event_id: str) -> dict[str, Any]:
        event = self._object("oria_commerce_event_get_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
        })
        return self._with_banner_url(event)

    def list_events(self, user_id: str, business_id: str) -> list[dict[str, Any]]:
        return self._list("oria_commerce_event_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
        })

    def update_event(self, user_id: str, event_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        return self._object("oria_commerce_event_update_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_title": str(fields.get("title", "")).strip(),
            "p_description": fields.get("description") or None,
            "p_venue": str(fields.get("venue", "")).strip(),
            "p_starts_at": _iso(fields.get("starts_at")),
            "p_ends_at": _iso(fields.get("ends_at")),
            "p_sales_open_at": _iso(fields.get("sales_open_at")),
            "p_sales_close_at": _iso(fields.get("sales_close_at")),
            "p_airtel_money_number": fields.get("airtel_money_number") or None,
            "p_moov_money_number": fields.get("moov_money_number") or None,
            "p_payment_instructions": fields.get("payment_instructions") or None,
        })

    def update_ticket_type(
        self, user_id: str, event_id: str, ticket_type_id: str, fields: Mapping[str, Any],
    ) -> dict[str, Any]:
        return self._object("oria_commerce_ticket_type_update_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_ticket_type_id": _uuid(ticket_type_id, "catégorie de billet"),
            "p_name": str(fields.get("name", "")).strip(),
            "p_description": fields.get("description") or None,
            "p_unit_price": int(fields.get("unit_price", -1)),
            "p_quantity_total": int(fields.get("quantity_total", 0)),
            "p_is_active": bool(fields.get("is_active", True)),
        })

    def archive_event(self, user_id: str, event_id: str) -> dict[str, Any]:
        return self._object("oria_commerce_event_archive_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
        })

    def set_event_banner_path(
        self, user_id: str, event_id: str, storage_path: str | None,
    ) -> dict[str, Any]:
        result = self._object("oria_commerce_event_banner_set_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_banner_storage_path": storage_path,
        })
        return self._with_banner_url(result)

    def set_event_status(self, user_id: str, event_id: str, status: str) -> dict[str, Any]:
        if status not in {"draft", "published", "cancelled", "completed"}:
            raise CommerceError(422, "Statut d'événement invalide.")
        return self._object("oria_commerce_event_set_status_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_status": status,
        })

    def create_ticket_type(self, user_id: str, event_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        return self._object("oria_commerce_ticket_type_create_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_name": str(fields.get("name", "")).strip(),
            "p_description": fields.get("description") or None,
            "p_unit_price": int(fields.get("unit_price", -1)),
            "p_quantity_total": int(fields.get("quantity_total", 0)),
        })

    def list_ticket_types(self, user_id: str, event_id: str) -> list[dict[str, Any]]:
        return self._list("oria_commerce_ticket_types_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
        })

    def get_public_event(self, slug: str) -> dict[str, Any]:
        if not re.fullmatch(r"[a-z0-9-]{3,100}", slug or ""):
            raise CommerceError(404, "Événement introuvable.")
        event = self._object("oria_commerce_event_public_get_v1", {"p_slug": slug})
        # The public event RPC deliberately returns only checkout fields. Resolve the
        # banner path separately so storage keys never become part of the public API.
        try:
            response = (
                self.client.table("oria_commerce_events")
                .select("banner_storage_path")
                .eq("slug", slug)
                .eq("status", "published")
                .limit(1)
                .execute()
            )
            rows = getattr(response, "data", None) or []
            path = rows[0].get("banner_storage_path") if rows and isinstance(rows[0], dict) else None
        except Exception:
            path = None
        event["banner_url"] = self._with_banner_url({"banner_storage_path": path}).get("banner_url")
        return event

    def create_public_order(self, slug: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        method = fields.get("payment_method")
        if method not in ONLINE_PAYMENT_METHODS:
            raise CommerceError(422, "Choisis Airtel Money ou Moov Money.")
        raw_token, token_hash = _token()
        payer_name = str(fields.get("payer_name") or "").strip()
        payer_phone = str(fields.get("payer_phone") or "").strip()
        if not 2 <= len(payer_name) <= 160:
            raise CommerceError(422, "Saisis le nom exact du titulaire du compte Mobile Money.")
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", payer_phone):
            raise CommerceError(422, "Saisis le numéro international du compte Mobile Money utilisé pour payer.")
        order = self._object("oria_commerce_public_order_create_v2", {
            "p_slug": slug,
            "p_ticket_type_id": _uuid(fields.get("ticket_type_id"), "catégorie de billet"),
            "p_quantity": int(fields.get("quantity", 0)),
            "p_buyer_name": str(fields.get("buyer_name", "")).strip(),
            "p_buyer_phone": str(fields.get("buyer_phone", "")).strip(),
            "p_buyer_email": str(fields.get("buyer_email", "")).strip() or None,
            "p_payer_name": str(fields.get("payer_name", "")).strip(),
            "p_payer_phone": str(fields.get("payer_phone", "")).strip(),
            "p_payment_method": method,
            "p_access_token_sha256": token_hash,
        })
        return {"order": order, "access_token": raw_token}

    def submit_public_payment(
        self, access_token: str, payer_name: str | None = None, payer_phone: str | None = None,
    ) -> dict[str, Any]:
        # Compatibility for clients with an older pending reservation. New reservations
        # persist these fields before checkout and only confirm the transfer here.
        name = str(payer_name or "").strip()
        phone = str(payer_phone or "").strip()
        token_hash = _hash_token(access_token)
        if name or phone:
            if not 2 <= len(name) <= 160:
                raise CommerceError(422, "Saisis le nom du titulaire du compte Mobile Money.")
            if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
                raise CommerceError(422, "Saisis le numéro international du compte ayant effectué le paiement.")
            return self._object("oria_commerce_public_order_submit_payment_v2", {
                "p_access_token_sha256": token_hash,
                "p_payer_name": name,
                "p_payer_phone": phone,
            })
        return self._object("oria_commerce_public_order_mark_payment_submitted_v3", {
            "p_access_token_sha256": token_hash,
        })

    def get_public_order(self, access_token: str) -> dict[str, Any]:
        return self._object("oria_commerce_public_order_get_v1", {
            "p_access_token_sha256": _hash_token(access_token),
        })

    def list_public_events_for_assistant(self, assistant_slug: str) -> list[dict[str, Any]]:
        if not re.fullmatch(r"[a-z0-9-]{3,100}", assistant_slug or ""):
            raise CommerceError(404, "Assistant public introuvable.")
        return self._list("oria_commerce_assistant_public_events_v1", {
            "p_slug": assistant_slug,
        })

    def create_assistant_order(
        self,
        assistant_slug: str,
        assistant_id: str,
        conversation_id: str,
        visitor_token: str,
        request_id: str,
        fields: Mapping[str, Any],
    ) -> dict[str, Any]:
        method = fields.get("payment_method")
        if method not in ONLINE_PAYMENT_METHODS:
            raise CommerceError(422, "Choisis Airtel Money ou Moov Money.")
        if not visitor_token or len(visitor_token) < 32 or len(visitor_token) > 256:
            raise CommerceError(401, "Session visiteur invalide.")
        try:
            request_uuid = _uuid(request_id, "demande")
            ticket_type_id = _uuid(fields.get("ticket_type_id"), "catégorie de billet")
            assistant_uuid = _uuid(assistant_id, "assistant")
            conversation_uuid = _uuid(conversation_id, "conversation")
            quantity = int(fields.get("quantity", 0))
        except (TypeError, ValueError) as exc:
            raise CommerceError(422, "Les informations de commande sont invalides.") from exc
        normalized = {
            "ticket_type_id": ticket_type_id,
            "quantity": quantity,
            "buyer_name": str(fields.get("buyer_name", "")).strip(),
            "buyer_phone": str(fields.get("buyer_phone", "")).strip(),
            "buyer_email": str(fields.get("buyer_email", "")).strip() or None,
            "payment_method": method,
        }
        payload_sha256 = hashlib.sha256(
            json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        _raw_token, access_token_sha256 = _token()
        result = self._object("oria_commerce_assistant_ticket_order_create_v1", {
            "p_slug": assistant_slug,
            "p_assistant_id": assistant_uuid,
            "p_conversation_id": conversation_uuid,
            "p_visitor_token_sha256": _hash_token(visitor_token),
            "p_request_id": request_uuid,
            "p_payload_sha256": payload_sha256,
            "p_ticket_type_id": ticket_type_id,
            "p_quantity": quantity,
            "p_buyer_name": normalized["buyer_name"],
            "p_buyer_phone": normalized["buyer_phone"],
            "p_buyer_email": normalized["buyer_email"],
            "p_payment_method": method,
            "p_access_token_sha256": access_token_sha256,
        })
        if not isinstance(result.get("order"), dict):
            raise CommerceError(503, "La commande de billets n'a pas pu être confirmée.")
        return result

    def list_assistant_orders(
        self, assistant_id: str, conversation_id: str, visitor_token: str
    ) -> list[dict[str, Any]]:
        return self._list("oria_commerce_assistant_ticket_orders_list_v1", {
            "p_assistant_id": _uuid(assistant_id, "assistant"),
            "p_conversation_id": _uuid(conversation_id, "conversation"),
            "p_visitor_token_sha256": _hash_token(visitor_token),
        })

    def submit_assistant_order_payment(
        self,
        assistant_id: str,
        conversation_id: str,
        visitor_token: str,
        order_id: str,
        payer_name: str,
        payer_phone: str,
    ) -> dict[str, Any]:
        name = str(payer_name or "").strip()
        phone = str(payer_phone or "").strip()
        if not 2 <= len(name) <= 160:
            raise CommerceError(422, "Saisis le nom du titulaire du compte Mobile Money.")
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
            raise CommerceError(422, "Saisis le numéro international du compte ayant effectué le paiement.")
        return self._object("oria_commerce_assistant_ticket_payment_submit_v2", {
            "p_assistant_id": _uuid(assistant_id, "assistant"),
            "p_conversation_id": _uuid(conversation_id, "conversation"),
            "p_visitor_token_sha256": _hash_token(visitor_token),
            "p_order_id": _uuid(order_id, "commande"),
            "p_payer_name": name,
            "p_payer_phone": phone,
        })

    def list_event_assistant_links(self, user_id: str, event_id: str) -> list[dict[str, Any]]:
        data = self._rpc("oria_commerce_event_assistant_links_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
        })
        if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
            raise CommerceError(503, "Réponse de la liste des assistants liés invalide.")
        return data

    def set_event_assistant_link(
        self, user_id: str, event_id: str, assistant_id: str, enabled: bool,
    ) -> dict[str, Any]:
        return self._object("oria_commerce_event_assistant_link_set_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_assistant_id": _uuid(assistant_id, "assistant"),
            "p_enabled": bool(enabled),
        })

    def list_orders(self, user_id: str, event_id: str) -> list[dict[str, Any]]:
        return self._list("oria_commerce_order_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
        })

    def create_manual_order(self, user_id: str, event_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        method = fields.get("payment_method")
        if method not in PAYMENT_METHODS:
            raise CommerceError(422, "Moyen de paiement invalide.")
        payer_name = str(fields.get("payer_name") or "").strip() or None
        payer_phone = str(fields.get("payer_phone") or "").strip() or None
        if method in {"airtel_money", "moov_money"}:
            if not payer_name or not 2 <= len(payer_name) <= 160:
                raise CommerceError(422, "Saisis le nom du titulaire du compte Mobile Money.")
            if not payer_phone or not re.fullmatch(r"\+[1-9][0-9]{7,14}", payer_phone):
                raise CommerceError(422, "Saisis le numéro international du compte Mobile Money.")

        buyer_name = str(fields.get("buyer_name") or "").strip()
        buyer_phone = str(fields.get("buyer_phone") or "").strip()
        buyer_email = str(fields.get("buyer_email") or "").strip().lower() or None
        if buyer_email and (
            len(buyer_email) > 320
            or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", buyer_email)
        ):
            raise CommerceError(422, "Adresse e-mail du client invalide.")

        raw_token, token_hash = _token()
        order = self._object("oria_commerce_order_create_manual_v3", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_ticket_type_id": _uuid(fields.get("ticket_type_id"), "catégorie de billet"),
            "p_quantity": int(fields.get("quantity", 0)),
            "p_buyer_name": buyer_name,
            "p_buyer_phone": buyer_phone,
            "p_buyer_email": buyer_email,
            "p_payment_method": method,
            "p_payer_name": payer_name,
            "p_payer_phone": payer_phone,
            "p_payment_note": fields.get("payment_note") or None,
            "p_access_token_sha256": token_hash,
        })
        event_slug = str(order.get("event_slug") or "")
        if method == "cash":
            validated = self.validate_payment(
                user_id, event_id, order["id"],
                payment_reference=None,
                note="Paiement en espèces reçu.",
            )
            order = {**order, **validated}

        if event_slug and raw_token:
            order["ticket_access_url"] = f"/e/{event_slug}?order={raw_token}"
        order["buyer_email"] = buyer_email
        return order

    def validate_payment(
        self,
        user_id: str,
        event_id: str,
        order_id: str,
        payment_reference: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        reference = payment_reference.strip() if payment_reference else None
        return self._object("oria_commerce_order_validate_payment_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_order_id": _uuid(order_id, "commande"),
            "p_payment_reference": reference,
            "p_payment_note": note,
        })

    def get_order_for_manager(self, user_id: str, event_id: str, order_id: str) -> dict[str, Any]:
        return self._object("oria_commerce_order_get_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_order_id": _uuid(order_id, "commande"),
        })

    def reject_payment(self, user_id: str, event_id: str, order_id: str, note: str | None = None) -> dict[str, Any]:
        return self._object("oria_commerce_order_reject_payment_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_order_id": _uuid(order_id, "commande"),
            "p_note": note,
        })

    def refund_order(
        self, user_id: str, event_id: str, order_id: str, reason: str
    ) -> dict[str, Any]:
        cleaned = str(reason or "").strip()
        if not 1 <= len(cleaned) <= 1000:
            raise CommerceError(422, "Indique le motif du remboursement.")
        return self._object("oria_commerce_order_refund_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_order_id": _uuid(order_id, "commande"),
            "p_reason": cleaned,
        })

    def checkin(self, user_id: str, event_id: str, qr_token: str) -> dict[str, Any]:
        try:
            token = str(UUID(qr_token))
        except (TypeError, ValueError, AttributeError) as exc:
            raise CommerceError(422, "Code QR invalide.") from exc
        return self._object("oria_commerce_ticket_checkin_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
            "p_qr_token": token,
        })

    @staticmethod
    def whatsapp_confirmation_url(phone: str, event_title: str, reference: str, total: int, currency: str) -> str:
        digits = re.sub(r"\D", "", phone or "")
        message = (
            f"Bonjour ! Votre paiement pour {event_title} est confirmé. "
            f"Commande {reference} — {total} {currency}. "
            "Votre billet électronique est prêt."
        )
        return f"https://wa.me/{digits}?text={quote(message)}"


    def create_marzpay_attempt(self, access_token: str) -> dict[str, Any]:
        """Create or return the single active MarzPay attempt for a public ticket order."""
        return self._object("oria_commerce_ticket_marzpay_attempt_create_v1", {
            "p_access_token_sha256": _hash_token(access_token),
            "p_provider_reference": str(uuid4()),
        })

    def update_marzpay_attempt(
        self,
        provider_reference: str,
        provider_transaction_uuid: str | None,
        status: str,
        provider_network: str | None = None,
        provider_mode: str | None = None,
        charge_amount: int | None = None,
        net_amount: int | None = None,
        failure_code: str | None = None,
        failure_message: str | None = None,
    ) -> dict[str, Any]:
        try:
            normalized_reference = str(UUID(provider_reference))
            normalized_transaction = (
                str(UUID(provider_transaction_uuid)) if provider_transaction_uuid else None
            )
        except (TypeError, ValueError, AttributeError) as exc:
            raise CommerceError(422, "Référence de tentative MarzPay invalide.") from exc
        return self._object("oria_commerce_ticket_marzpay_attempt_update_v1", {
            "p_provider_reference": normalized_reference,
            "p_provider_transaction_uuid": normalized_transaction,
            "p_status": status,
            "p_provider_network": provider_network,
            "p_provider_mode": provider_mode,
            "p_charge_amount": charge_amount,
            "p_net_amount": net_amount,
            "p_failure_code": failure_code,
            "p_failure_message": failure_message,
        })

    def process_marzpay_event(
        self,
        envelope: Mapping[str, Any],
        payload_sha256: str,
        event_key: str | None = None,
    ) -> dict[str, Any]:
        """Pass a verified webhook or authenticated status result to one atomic SQL RPC."""
        data = envelope.get("data")
        data = data if isinstance(data, Mapping) else {}
        transaction = envelope.get("transaction") or data.get("transaction")
        if not isinstance(transaction, Mapping):
            raise CommerceError(422, "Notification MarzPay sans transaction.")
        try:
            reference = str(UUID(str(transaction.get("reference") or "")))
            transaction_uuid = str(UUID(str(transaction.get("uuid") or "")))
        except (TypeError, ValueError, AttributeError) as exc:
            raise CommerceError(422, "Référence de transaction MarzPay invalide.") from exc

        collection = envelope.get("collection") or data.get("collection")
        collection = collection if isinstance(collection, Mapping) else {}
        amount_data = transaction.get("amount") or collection.get("amount")
        amount = None
        currency = None
        if isinstance(amount_data, Mapping):
            raw_amount = amount_data.get("raw")
            try:
                if raw_amount is not None:
                    amount = int(raw_amount)
            except (TypeError, ValueError, OverflowError):
                amount = None
            currency = str(amount_data.get("currency") or "").strip() or None

        event_type = str(envelope.get("event_type") or data.get("event_type") or "").strip()
        status = str(transaction.get("status") or "").strip().lower()
        if not event_type:
            event_type = {
                "completed": "collection.completed",
                "failed": "collection.failed",
                "cancelled": "collection.cancelled",
            }.get(status, "collection.unknown")

        stable_key = event_key or hashlib.sha256(
            f"marzpay|{reference}|{transaction_uuid}|{event_type}|{status}|{payload_sha256}".encode("utf-8")
        ).hexdigest()
        phone_number = str(transaction.get("phone_number") or collection.get("phone_number") or "").strip() or None

        return self._object("oria_commerce_ticket_marzpay_process_event_v1", {
            "p_event_key": stable_key,
            "p_event_type": event_type,
            "p_provider_reference": reference,
            "p_provider_transaction_uuid": transaction_uuid,
            "p_transaction_status": status,
            "p_amount": amount,
            "p_currency": currency,
            "p_phone_number": phone_number,
            "p_payload_sha256": payload_sha256,
        })
