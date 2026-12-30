"""ORIA Commerce C3 ticketing service.

One transaction engine serves dashboard sales, public checkout and future assistant sales.
Payments are manually verified in this MVP; no provider API is called here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import unicodedata
from datetime import date, datetime, timezone
from typing import Any, Mapping
from urllib.parse import quote
from uuid import UUID, uuid4

from app.services.oria_commerce_service import CommerceError
from app.services.oria_commerce_ticketing_payments import get_ticketing_payment_adapter
from app.services.marzpay_client import MarzPayClient, MarzPayError
from app.services.safripay_client import SafriPayClient, SafriPayError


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


def _ensure_event_not_ended(event: Mapping[str, Any]) -> None:
    """Prevent checkout once an event's end time (or start time when no end is set) has passed."""
    boundary = event.get("ends_at") or event.get("starts_at")
    if not boundary:
        return
    try:
        event_end = datetime.fromisoformat(str(boundary).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise CommerceError(503, "La date de fin de cet événement est invalide.") from exc
    if event_end.tzinfo is None or event_end.utcoffset() is None:
        raise CommerceError(503, "La date de fin de cet événement ne contient pas de fuseau horaire.")
    if event_end.astimezone(timezone.utc) <= datetime.now(timezone.utc):
        raise CommerceError(410, "Les réservations pour cet événement sont terminées.")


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
        params = {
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
        }
        rpc_name = (
            "oria_commerce_ticketing_marketplace_event_create_v1"
            if fields.get("marketplace_mode") is True
            else "oria_commerce_event_create_v1"
        )
        return self._object(rpc_name, params)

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
        if not re.fullmatch(r"[a-z0-9]+([a-z0-9-]{1,98}[a-z0-9])?", slug or ""):
            raise CommerceError(404, "Événement introuvable.")
        event = self._object("oria_commerce_ticketing_marketplace_public_event_get_v1", {"p_slug": slug})
        # The public RPC returns checkout fields only. Resolve the banner path separately.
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
        payment_mode = os.getenv("TICKETING_PAYMENT_ADAPTER", "manual").strip().lower()
        if payment_mode == "safripay_checkout":
            event["payment_mode"] = "hosted_checkout"
            event["payment_provider"] = "safripay"
            event["payment_methods"] = ["safripay_checkout"]
        elif payment_mode == "marzpay":
            # MarzPay currently documents Airtel Money only for Gabon.
            event["payment_mode"] = "ussd_push"
            event["payment_provider"] = "marzpay"
            event["payment_methods"] = ["airtel_money"]
        else:
            event["payment_mode"] = "manual_transfer"
            event["payment_methods"] = [
                method for method, number in (
                    ("airtel_money", event.get("airtel_money_number")),
                    ("moov_money", event.get("moov_money_number")),
                ) if number
            ]
        return event

    def list_public_events(self, limit: int = 12) -> list[dict[str, Any]]:
        """Return only upcoming events explicitly registered in the standalone marketplace."""
        safe_limit = max(1, min(int(limit), 100))
        rows = self._list("oria_commerce_ticketing_marketplace_public_events_list_v1", {
            "p_limit": safe_limit,
        })
        if not isinstance(rows, list):
            raise CommerceError(503, "Réponse de catalogue de billetterie invalide.")
        events: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            event = dict(row)
            self._with_banner_url(event)
            event.pop("banner_storage_path", None)
            events.append(event)
        return events

    def list_past_public_events(self, limit: int = 48) -> list[dict[str, Any]]:
        """Return completed marketplace events for the public archive, newest first."""
        safe_limit = max(1, min(int(limit), 100))
        rows = self._list("oria_commerce_ticketing_marketplace_past_events_list_v1", {
            "p_limit": safe_limit,
        })
        if not isinstance(rows, list):
            raise CommerceError(503, "Réponse des archives de billetterie invalide.")
        events: list[dict[str, Any]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            event = dict(row)
            self._with_banner_url(event)
            event.pop("banner_storage_path", None)
            events.append(event)
        return events

    def create_public_order(self, slug: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        mode = os.getenv("TICKETING_PAYMENT_ADAPTER", "manual").strip().lower()
        if mode == "safripay_checkout":
            return self.create_public_order_safripay(slug, fields)
        if mode == "marzpay":
            return self.create_public_order_marzpay(slug, fields)

        adapter = get_ticketing_payment_adapter()
        # Load and validate the published marketplace event and manual payment
        # destination before reserving stock. Missing instructions must not strand a checkout.
        method = fields.get("payment_method")
        if method not in ONLINE_PAYMENT_METHODS:
            raise CommerceError(422, "Choisis Airtel Money ou Moov Money.")
        event = self.get_public_event(slug)
        _ensure_event_not_ended(event)
        payment_preview = adapter.prepare_checkout({
            "payment_method": method,
            "airtel_money_number": event.get("airtel_money_number"),
            "moov_money_number": event.get("moov_money_number"),
            "payment_instructions": event.get("payment_instructions"),
        })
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
        return {"order": order, "access_token": raw_token, "payment": payment_preview}

    def quote_public_checkout(
        self, slug: str, fields: Mapping[str, Any],
    ) -> dict[str, Any]:
        event = self.get_public_event(slug)
        _ensure_event_not_ended(event)
        ticket_type_id = _uuid(fields.get("ticket_type_id"), "catégorie de billet")
        ticket_type = next(
            (item for item in event.get("ticket_types", []) if str(item.get("id")) == ticket_type_id),
            None,
        )
        if not isinstance(ticket_type, dict):
            raise CommerceError(404, "Catégorie de billet introuvable.")
        quantity = int(fields.get("quantity", 0))
        if quantity < 1 or quantity > 8:
            raise CommerceError(422, "La quantité doit être comprise entre 1 et 8.")
        if int(ticket_type.get("available") or 0) < quantity:
            raise CommerceError(409, "Le nombre de billets demandé n'est plus disponible.")
        ticket_amount = int(ticket_type.get("unit_price") or 0) * quantity
        method = str(fields.get("payment_method") or "").strip()
        payer_phone = str(fields.get("payer_phone") or "").strip()
        mode = os.getenv("TICKETING_PAYMENT_ADAPTER", "manual").strip().lower()

        if mode == "safripay_checkout":
            if method != "safripay_checkout":
                raise CommerceError(422, "Choisis le paiement sécurisé SAFRIPAY.")
            if ticket_amount <= 0:
                raise CommerceError(422, "SAFRIPAY Checkout ne prend pas en charge les commandes gratuites.")
            # Le Checkout hébergé présente les frais appliqués par SAFRIPAY et laisse
            # le client choisir son opérateur. Aucun tarif fixe n'est inventé ici.
            fee = 0
            total = ticket_amount
            provider = "safripay"
        elif mode == "marzpay":
            if method != "airtel_money":
                raise CommerceError(422, "MarzPay prend actuellement en charge Airtel Money au Gabon.")
            if not re.fullmatch(r"\+241[0-9]{8}", payer_phone):
                raise CommerceError(422, "Saisis un numéro Airtel Money gabonais au format +241XXXXXXXX.")
            try:
                quote = MarzPayClient().collection_total_for_net(ticket_amount, payer_phone)
            except MarzPayError as exc:
                raise CommerceError(503, str(exc)) from exc
            fee = int(quote["customer_fee_amount"])
            total = int(quote["checkout_amount"])
            provider = "marzpay"
        else:
            adapter = get_ticketing_payment_adapter()
            if method not in ONLINE_PAYMENT_METHODS:
                raise CommerceError(422, "Choisis Airtel Money ou Moov Money.")
            adapter.prepare_checkout({
                "payment_method": method,
                "airtel_money_number": event.get("airtel_money_number"),
                "moov_money_number": event.get("moov_money_number"),
                "payment_instructions": event.get("payment_instructions"),
            })
            fee = 0
            total = ticket_amount
            provider = "manual_mobile_money"

        return {
            "ticket_amount": ticket_amount,
            "customer_fee_amount": fee,
            "checkout_amount": total,
            "currency": event.get("currency") or "XAF",
            "provider": provider,
            "payment_method": method,
        }


    def create_public_order_safripay(
        self, slug: str, fields: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Create an internal ticket order and a SAFRIPAY hosted checkout order."""
        if str(fields.get("payment_method") or "").strip() != "safripay_checkout":
            raise CommerceError(422, "Choisis le paiement sécurisé SAFRIPAY.")

        buyer_name = str(fields.get("buyer_name") or "").strip()
        buyer_phone = str(fields.get("buyer_phone") or "").strip()
        buyer_email = str(fields.get("buyer_email") or "").strip() or None
        if not 2 <= len(buyer_name) <= 160:
            raise CommerceError(422, "Saisis ton nom complet.")
        if not re.fullmatch(r"\+241[0-9]{8}", buyer_phone):
            raise CommerceError(422, "Saisis un numéro gabonais au format +241XXXXXXXX.")

        event = self.get_public_event(slug)
        _ensure_event_not_ended(event)
        ticket_type_id = _uuid(fields.get("ticket_type_id"), "catégorie de billet")
        ticket_type = next(
            (item for item in event.get("ticket_types", []) if str(item.get("id")) == ticket_type_id),
            None,
        )
        if not isinstance(ticket_type, dict):
            raise CommerceError(404, "Catégorie de billet introuvable.")
        quantity = int(fields.get("quantity", 0))
        if quantity < 1 or quantity > 8:
            raise CommerceError(422, "La quantité doit être comprise entre 1 et 8.")
        ticket_amount = int(ticket_type.get("unit_price") or 0) * quantity
        if ticket_amount <= 0:
            raise CommerceError(422, "SAFRIPAY Checkout ne prend pas en charge les commandes gratuites.")
        if (event.get("currency") or "XAF") != "XAF":
            raise CommerceError(422, "SAFRIPAY Checkout est configuré ici uniquement en FCFA (XAF).")

        expected_amount = fields.get("expected_checkout_amount")
        expected_fee = fields.get("expected_checkout_fee_amount")
        if expected_amount is None or expected_fee is None:
            raise CommerceError(422, "Confirme d'abord le récapitulatif avant de lancer SAFRIPAY.")
        try:
            expected_amount = int(expected_amount)
            expected_fee = int(expected_fee)
        except (TypeError, ValueError) as exc:
            raise CommerceError(422, "Le récapitulatif de paiement est invalide.") from exc
        if expected_amount != ticket_amount or expected_fee != 0:
            raise CommerceError(409, "Le prix du billet a changé. Actualise le récapitulatif.")

        client = SafriPayClient()
        try:
            client.ensure_ready()
        except SafriPayError as exc:
            raise CommerceError(503, str(exc)) from exc

        provider_reference = str(uuid4())
        raw_token, token_hash = _token()
        order = self._object("oria_commerce_public_order_create_safripay_v1", {
            "p_slug": slug,
            "p_ticket_type_id": ticket_type_id,
            "p_quantity": quantity,
            "p_buyer_name": buyer_name,
            "p_buyer_phone": buyer_phone,
            "p_buyer_email": buyer_email,
            "p_payer_name": buyer_name,
            "p_payer_phone": buyer_phone,
            "p_payment_method": "safripay_checkout",
            "p_access_token_sha256": token_hash,
            "p_checkout_amount": ticket_amount,
            "p_checkout_fee_amount": 0,
        })
        self._object("oria_commerce_ticketing_safripay_attempt_create_v1", {
            "p_order_id": _uuid(order.get("id"), "commande"),
            "p_provider_reference": provider_reference,
            "p_checkout_amount": ticket_amount,
            "p_customer_fee_amount": 0,
        })

        redirect_url = os.getenv("SAFRIPAY_REDIRECT_URL", "").strip()
        if redirect_url:
            redirect_url = redirect_url.replace("{slug}", quote(slug, safe=""))
        payment: dict[str, Any] = {
            "adapter": "safripay",
            "mode": "redirect",
            "provider": "safripay",
            "status": "processing",
            "instructions": "Tu vas être redirigé vers la page sécurisée SAFRIPAY pour choisir Airtel Money ou Moov Money et confirmer le paiement.",
            "automatic_confirmation": True,
            "issues_tickets": False,
            "ticket_amount": ticket_amount,
            "customer_fee_amount": 0,
            "checkout_amount": ticket_amount,
            "provider_reference": provider_reference,
        }

        def mark_ambiguous(note: str) -> None:
            try:
                self._object("oria_commerce_ticketing_safripay_attempt_ambiguous_v1", {
                    "p_provider_reference": provider_reference,
                    "p_failure_note": note[:1000],
                })
            except CommerceError:
                pass
            payment["status"] = "ambiguous"
            payment["instructions"] = (
                "La réponse de SAFRIPAY est incertaine. Ne relance pas le paiement ; "
                "la commande reste réservée pendant la vérification."
            )

        try:
            response = client.create_checkout_order(
                amount=ticket_amount,
                currency="XAF",
                client_order_id=provider_reference,
                customer_name=buyer_name,
                customer_mobile=buyer_phone,
                note=f"ORIA TICKET - {str(event.get('title') or 'Billet')}"[:50],
                redirect_url=redirect_url or None,
            )
            provider_order_id = str(response["order_id"])
            self._object("oria_commerce_ticketing_safripay_attempt_started_v1", {
                "p_provider_reference": provider_reference,
                "p_provider_order_id": provider_order_id,
            })
            payment["payment_url"] = response["payment_url"]
            payment["provider_order_id"] = provider_order_id
            payment["provider_status"] = str(response.get("status") or "pending")
        except SafriPayError as exc:
            if exc.definitive:
                try:
                    self._object("oria_commerce_ticketing_safripay_collection_failed_v1", {
                        "p_provider_reference": provider_reference,
                        "p_failure_note": str(exc)[:1000],
                    })
                    payment["status"] = "failed"
                    payment["instructions"] = "SAFRIPAY a refusé la commande. Aucun billet n'a été émis."
                except CommerceError:
                    mark_ambiguous(str(exc))
            else:
                # A timeout may happen after SAFRIPAY created the hosted order.
                # Never submit a second order automatically with a new reference.
                mark_ambiguous(str(exc))
        except CommerceError as exc:
            # SAFRIPAY may have created the order before a local persistence failure.
            mark_ambiguous(str(exc))

        return {"order": order, "access_token": raw_token, "payment": payment}

    def verify_safripay_webhook(self, raw_body: bytes, signature_header: str | None) -> bool:
        return SafriPayClient().verify_webhook_signature(
            raw_body=raw_body,
            signature_header=signature_header,
        )

    def handle_safripay_webhook(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Verify the live SAFRIPAY order state before changing ticket order state."""
        event_type = str(
            payload.get("event") or payload.get("type") or payload.get("event_type") or ""
        ).strip().lower()
        data = payload.get("data")
        data = data if isinstance(data, dict) else payload
        nested = data.get("order")
        if isinstance(nested, dict):
            data = {**data, **nested}

        client_order_id = str(data.get("client_order_id") or "").strip()
        provider_order_id = str(data.get("order_id") or data.get("id") or "").strip()
        lookup_key = provider_order_id or client_order_id
        if not lookup_key:
            raise CommerceError(422, "Webhook SAFRIPAY sans identifiant de commande.")

        try:
            status_data = SafriPayClient().get_checkout_order(lookup_key)
        except SafriPayError as exc:
            raise CommerceError(503, f"Vérification SAFRIPAY impossible : {exc}") from exc

        status = str(status_data.get("status") or "").strip().lower()
        client_order_id = str(
            status_data.get("client_order_id") or client_order_id
        ).strip()
        provider_order_id = str(
            status_data.get("order_id") or provider_order_id
        ).strip()

        if client_order_id:
            try:
                provider_reference = str(UUID(client_order_id))
            except (TypeError, ValueError, AttributeError) as exc:
                raise CommerceError(422, "Référence interne SAFRIPAY invalide.") from exc
        elif provider_order_id:
            reference_result = self._object(
                "oria_commerce_ticketing_safripay_attempt_reference_v1",
                {"p_provider_order_id": provider_order_id},
            )
            provider_reference = str(reference_result.get("provider_reference") or "")
            try:
                provider_reference = str(UUID(provider_reference))
            except (TypeError, ValueError, AttributeError) as exc:
                raise CommerceError(422, "Commande SAFRIPAY inconnue.") from exc
        else:
            raise CommerceError(422, "La commande SAFRIPAY ne permet pas de retrouver la commande ORIA.")

        if status == "paid" or event_type == "order.paid":
            # A paid event is only a hint. The authenticated GET above is authoritative.
            if status != "paid":
                raise CommerceError(503, "SAFRIPAY signale un paiement, mais son statut serveur n'est pas encore payé.")
            amount = SafriPayClient.amount_to_xaf(status_data.get("amount"))
            currency = str(status_data.get("currency") or "").upper()
            result = self._object("oria_commerce_ticketing_safripay_collection_complete_v1", {
                "p_provider_reference": provider_reference,
                "p_provider_order_id": provider_order_id,
                "p_paid_amount": amount,
                "p_currency": currency,
            })
            return result

        if status in {"expired", "cancelled", "failed"} or event_type == "order.expired":
            if status not in {"expired", "cancelled", "failed"}:
                raise CommerceError(503, "SAFRIPAY signale une expiration, mais son statut serveur n'est pas encore final.")
            return self._object("oria_commerce_ticketing_safripay_collection_failed_v1", {
                "p_provider_reference": provider_reference,
                "p_failure_note": f"SAFRIPAY order {status or event_type}",
            })

        return {"status": "ignored", "provider_status": status or event_type}

    def create_public_order_marzpay(
        self, slug: str, fields: Mapping[str, Any],
    ) -> dict[str, Any]:
        method = str(fields.get("payment_method") or "").strip()
        if method != "airtel_money":
            raise CommerceError(422, "MarzPay prend actuellement en charge Airtel Money au Gabon.")
        payer_name = str(fields.get("payer_name") or "").strip()
        payer_phone = str(fields.get("payer_phone") or "").strip()
        if not 2 <= len(payer_name) <= 160:
            raise CommerceError(422, "Saisis le nom du titulaire du compte Airtel Money.")
        if not re.fullmatch(r"\+241[0-9]{8}", payer_phone):
            raise CommerceError(422, "Saisis un numéro Airtel Money gabonais au format +241XXXXXXXX.")

        callback_url = os.getenv("MARZPAY_WEBHOOK_URL", "").strip()
        if not callback_url.startswith("https://"):
            raise CommerceError(503, "L'URL HTTPS du webhook MarzPay n'est pas configurée côté serveur.")

        event = self.get_public_event(slug)
        _ensure_event_not_ended(event)
        ticket_type_id = _uuid(fields.get("ticket_type_id"), "catégorie de billet")
        ticket_type = next(
            (item for item in event.get("ticket_types", []) if str(item.get("id")) == ticket_type_id),
            None,
        )
        if not isinstance(ticket_type, dict):
            raise CommerceError(404, "Catégorie de billet introuvable.")
        quantity = int(fields.get("quantity", 0))
        if quantity < 1 or quantity > 8:
            raise CommerceError(422, "La quantité doit être comprise entre 1 et 8.")
        ticket_subtotal = int(ticket_type.get("unit_price") or 0) * quantity
        if ticket_subtotal <= 0:
            raise CommerceError(422, "Le paiement MarzPay ne prend pas en charge une commande gratuite.")

        client = MarzPayClient()
        try:
            quote = client.collection_total_for_net(ticket_subtotal, payer_phone)
        except MarzPayError as exc:
            raise CommerceError(503, str(exc)) from exc

        expected_checkout_amount = fields.get("expected_checkout_amount")
        expected_checkout_fee = fields.get("expected_checkout_fee_amount")
        if expected_checkout_amount is None or expected_checkout_fee is None:
            raise CommerceError(422, "Le devis des frais doit être confirmé avant de lancer le paiement.")
        try:
            expected_checkout_amount = int(expected_checkout_amount)
            expected_checkout_fee = int(expected_checkout_fee)
        except (TypeError, ValueError) as exc:
            raise CommerceError(422, "Le devis des frais confirmé est invalide.") from exc
        if (
            expected_checkout_amount != int(quote["checkout_amount"])
            or expected_checkout_fee != int(quote["customer_fee_amount"])
        ):
            raise CommerceError(409, "Les frais de paiement ont changé. Actualisez le devis avant de confirmer.")

        provider_reference = str(uuid4())
        raw_token, token_hash = _token()
        try:
            order = self._object("oria_commerce_public_order_create_v3", {
                "p_slug": slug,
                "p_ticket_type_id": ticket_type_id,
                "p_quantity": quantity,
                "p_buyer_name": str(fields.get("buyer_name", "")).strip(),
                "p_buyer_phone": str(fields.get("buyer_phone", "")).strip(),
                "p_buyer_email": str(fields.get("buyer_email", "")).strip() or None,
                "p_payer_name": payer_name,
                "p_payer_phone": payer_phone,
                "p_payment_method": "airtel_money",
                "p_access_token_sha256": token_hash,
                "p_checkout_amount": int(quote["checkout_amount"]),
                "p_checkout_fee_amount": int(quote["customer_fee_amount"]),
            })
            self._object("oria_commerce_ticketing_payment_attempt_create_v1", {
                "p_order_id": _uuid(order.get("id"), "commande"),
                "p_provider_reference": provider_reference,
                "p_checkout_amount": int(quote["checkout_amount"]),
                "p_customer_fee_amount": int(quote["customer_fee_amount"]),
            })
        except CommerceError:
            raise

        payment: dict[str, Any] = {
            "adapter": "marzpay",
            "mode": "ussd_push",
            "provider": "airtel_money",
            "status": "processing",
            "instructions": "Une demande de paiement a été envoyée sur votre téléphone. Validez-la dans votre menu Airtel Money.",
            "automatic_confirmation": True,
            "issues_tickets": False,
            "ticket_amount": ticket_subtotal,
            "customer_fee_amount": int(quote["customer_fee_amount"]),
            "checkout_amount": int(quote["checkout_amount"]),
            "provider_reference": provider_reference,
        }
        def mark_collection_ambiguous(note: str) -> None:
            try:
                self._object("oria_commerce_ticketing_payment_attempt_ambiguous_v1", {
                    "p_provider_reference": provider_reference,
                    "p_failure_note": note[:1000],
                })
            except CommerceError:
                pass
            payment["status"] = "ambiguous"
            payment["instructions"] = (
                "La réponse du prestataire est incertaine. Ne relancez pas le paiement ; "
                "votre commande reste réservée pendant la vérification."
            )

        try:
            response = client.start_collection(
                amount=int(quote["checkout_amount"]),
                phone_number=payer_phone,
                reference=provider_reference,
                description=f"Billet {str(event.get('title') or 'événement')}"[:255],
                callback_url=callback_url,
                metadata=[{"order_id": str(order["id"])}],
            )
            transaction = response.get("transaction") if isinstance(response.get("transaction"), dict) else {}
            transaction_uuid = transaction.get("uuid")
            if not transaction_uuid:
                raise MarzPayError("MarzPay n'a pas renvoyé l'identifiant de transaction.")
            self._object("oria_commerce_ticketing_payment_attempt_started_v1", {
                "p_provider_reference": provider_reference,
                "p_provider_transaction_uuid": str(transaction_uuid),
            })
            payment["provider_transaction_uuid"] = str(transaction_uuid)
            payment["provider_status"] = str(transaction.get("status") or "processing")
        except MarzPayError as exc:
            if exc.definitive:
                try:
                    self._object("oria_commerce_ticketing_marzpay_collection_failed_v1", {
                        "p_provider_reference": provider_reference,
                        "p_failed_status": "failed",
                        "p_failure_note": str(exc)[:1000],
                    })
                    payment["status"] = "failed"
                    payment["instructions"] = "Le prestataire a refusé le paiement. Aucun billet n'a été émis."
                except CommerceError:
                    mark_collection_ambiguous(str(exc))
            else:
                # A timeout or 5xx can occur after MarzPay has accepted the USSD request.
                # Keep inventory reserved; never issue a second collection automatically.
                mark_collection_ambiguous(str(exc))
        except CommerceError as exc:
            # The provider may have accepted the payment even if recording its create
            # response failed. Keep the order reserved for webhook reconciliation.
            mark_collection_ambiguous(str(exc))
        return {
            "order": order,
            "access_token": raw_token,
            "payment": payment,
        }

    def verify_marzpay_webhook(
        self, raw_body: bytes, timestamp: str | None, signature_header: str | None,
    ) -> bool:
        return MarzPayClient().verify_webhook_signature(
            raw_body=raw_body,
            timestamp=timestamp,
            signature_header=signature_header,
        )

    @staticmethod
    def _marzpay_raw_amount(value: Any) -> int | None:
        if isinstance(value, dict):
            value = value.get("raw")
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def handle_marzpay_webhook(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        event_type = str(payload.get("event_type") or "")
        transaction = payload.get("transaction")
        transaction = transaction if isinstance(transaction, dict) else {}
        reference = transaction.get("reference")
        transaction_uuid = transaction.get("uuid")
        if not reference or not transaction_uuid:
            raise CommerceError(422, "Webhook MarzPay sans référence ou identifiant de transaction.")

        try:
            provider_reference = str(UUID(str(reference)))
            provider_transaction_uuid = str(UUID(str(transaction_uuid)))
        except (TypeError, ValueError, AttributeError) as exc:
            raise CommerceError(422, "Référence de webhook MarzPay invalide.") from exc

        if event_type.startswith("disbursement."):
            if event_type in {"disbursement.failed", "disbursement.cancelled"}:
                return self._object("oria_commerce_ticketing_marzpay_payout_failed_v1", {
                    "p_provider_reference": provider_reference,
                    "p_failure_status": "cancelled" if event_type.endswith("cancelled") else "failed",
                    "p_failure_note": event_type,
                })
            if event_type != "disbursement.completed" or transaction.get("status") != "completed":
                return {"status": "ignored", "event_type": event_type}

            disbursement = payload.get("disbursement")
            disbursement = disbursement if isinstance(disbursement, dict) else {}
            transferred_amount = self._marzpay_raw_amount(
                disbursement.get("amount") or transaction.get("amount")
            )
            if transferred_amount is None:
                try:
                    details = MarzPayClient().get_disbursement(provider_transaction_uuid)
                except MarzPayError:
                    details = {}
                detail_transaction = (
                    details.get("transaction") if isinstance(details.get("transaction"), dict) else details
                )
                detail_disbursement = (
                    details.get("disbursement") if isinstance(details.get("disbursement"), dict)
                    else details.get("withdrawal") if isinstance(details.get("withdrawal"), dict)
                    else {}
                )
                transferred_amount = self._marzpay_raw_amount(
                    detail_disbursement.get("amount") or detail_transaction.get("amount")
                )
            if transferred_amount is None:
                return self._object("oria_commerce_ticketing_marzpay_payout_ambiguous_v1", {
                    "p_provider_reference": provider_reference,
                    "p_admin_note": "Webhook de décaissement reçu, mais le montant transféré n'a pas pu être rapproché.",
                })
            return self._object("oria_commerce_ticketing_marzpay_payout_complete_v1", {
                "p_provider_reference": provider_reference,
                "p_provider_transaction_uuid": provider_transaction_uuid,
                "p_transferred_amount": transferred_amount,
            })

        if event_type in {"collection.failed", "collection.cancelled"}:
            return self._object("oria_commerce_ticketing_marzpay_collection_failed_v1", {
                "p_provider_reference": provider_reference,
                "p_failed_status": "cancelled" if event_type.endswith("cancelled") else "failed",
                "p_failure_note": event_type,
            })
        if event_type != "collection.completed" or transaction.get("status") != "completed":
            return {"status": "ignored", "event_type": event_type}

        amount = self._marzpay_raw_amount(transaction.get("amount"))
        collection = payload.get("collection")
        collection = collection if isinstance(collection, dict) else {}
        fee = self._marzpay_raw_amount(collection.get("charge") or transaction.get("charge"))
        net = self._marzpay_raw_amount(collection.get("net_amount") or transaction.get("net_amount"))
        if amount is None or fee is None or net is None:
            # The webhook is signed, but we still retrieve the transaction to reconcile
            # the exact amount/fee before issuing tickets.
            try:
                details = MarzPayClient().get_transaction(provider_transaction_uuid)
            except MarzPayError:
                details = {}
            detail_transaction = details.get("transaction") if isinstance(details.get("transaction"), dict) else details
            detail_collection = details.get("collection") if isinstance(details.get("collection"), dict) else {}
            if amount is None:
                amount = self._marzpay_raw_amount(detail_transaction.get("amount"))
            if fee is None:
                fee = self._marzpay_raw_amount(detail_collection.get("charge") or detail_transaction.get("charge"))
            if net is None:
                net = self._marzpay_raw_amount(detail_collection.get("net_amount") or detail_transaction.get("net_amount"))

        if amount is None or fee is None or net is None:
            return self._object("oria_commerce_ticketing_payment_attempt_ambiguous_v1", {
                "p_provider_reference": provider_reference,
                "p_failure_note": "Webhook signé reçu, mais les montants réels n'ont pas pu être rapprochés.",
            })

        return self._object("oria_commerce_ticketing_marzpay_collection_complete_v1", {
            "p_provider_reference": provider_reference,
            "p_provider_transaction_uuid": provider_transaction_uuid,
            "p_collected_amount": amount,
            "p_provider_fee_amount": fee,
            "p_provider_net_amount": net,
        })


    def submit_public_payment(
        self, access_token: str, payer_name: str | None = None, payer_phone: str | None = None,
    ) -> dict[str, Any]:
        get_ticketing_payment_adapter()  # fail closed if the manual adapter is disabled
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

    def track_public_event_view(self, slug: str, visitor_token: str) -> dict[str, Any]:
        normalized_slug = str(slug or "").strip().lower()
        token = str(visitor_token or "").strip()
        if not re.fullmatch(r"[a-z0-9]+([a-z0-9-]{1,98}[a-z0-9])?", normalized_slug):
            raise CommerceError(404, "Événement introuvable.")
        if not 32 <= len(token) <= 256:
            raise CommerceError(422, "Identifiant de visite invalide.")
        return self._object("oria_commerce_ticketing_public_track_view_v1", {
            "p_slug": normalized_slug,
            "p_visitor_token_sha256": _hash_token(token),
        })

    def get_public_payment_capabilities(self) -> dict[str, Any]:
        """Expose public payment options without returning any provider credentials."""
        mode = os.getenv("TICKETING_PAYMENT_ADAPTER", "manual").strip().lower()
        if mode == "safripay_checkout":
            return {
                "provider": "safripay",
                "payment_mode": "hosted_checkout",
                "payment_methods": ["safripay_checkout"],
                "requires_event_destination": False,
                "payout_operators": [],
            }
        marzpay = mode == "marzpay"
        return {
            "provider": "marzpay" if marzpay else "manual_mobile_money",
            "payment_mode": "ussd_push" if marzpay else "manual_transfer",
            "payment_methods": ["airtel_money"],
            "requires_event_destination": not marzpay,
            "payout_operators": ["airtel_money"],
        }

    def get_marketplace_commercial_summary(
        self, user_id: str, business_id: str, start_date: str, end_date: str,
    ) -> dict[str, Any]:
        """Return financial analytics scoped to ORIA TICKET marketplace allocations only."""
        try:
            start = date.fromisoformat(str(start_date))
            end = date.fromisoformat(str(end_date))
        except (TypeError, ValueError) as exc:
            raise CommerceError(422, "Dates de bilan invalides.") from exc
        if end < start or (end - start).days > 365:
            raise CommerceError(422, "La période du bilan doit aller de 1 à 366 jours.")
        return self._object("oria_commerce_ticketing_marketplace_business_summary_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_start_date": start.isoformat(),
            "p_end_date": end.isoformat(),
        })

    def get_event_analytics(self, user_id: str, event_id: str) -> dict[str, Any]:
        return self._object("oria_commerce_ticketing_event_analytics_get_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_event_id": _uuid(event_id, "événement"),
        })

    def get_ticketing_admin_overview(self) -> dict[str, Any]:
        return self._object("oria_commerce_ticketing_admin_overview_v1", {})

    def update_ticketing_payout_admin(
        self,
        payout_request_id: str,
        status: str,
        provider_reference: str | None = None,
        admin_note: str | None = None,
    ) -> dict[str, Any]:
        allowed = {"processing", "ambiguous", "completed", "failed"}
        if status not in allowed:
            raise CommerceError(422, "Statut de reversement invalide.")
        reference = str(provider_reference or "").strip() or None
        note = str(admin_note or "").strip() or None
        if reference and not 3 <= len(reference) <= 160:
            raise CommerceError(422, "La référence de paiement doit contenir entre 3 et 160 caractères.")
        if note and len(note) > 1000:
            raise CommerceError(422, "La note administrative est trop longue.")
        if status == "completed" and not reference:
            raise CommerceError(422, "La référence du transfert confirmé est obligatoire.")
        if status in {"ambiguous", "failed"} and not note:
            raise CommerceError(422, "Une explication est obligatoire pour ce statut.")
        return self._object("oria_commerce_ticketing_payout_admin_update_v1", {
            "p_payout_request_id": _uuid(payout_request_id, "demande de reversement"),
            "p_status": status,
            "p_provider_reference": reference,
            "p_admin_note": note,
        })

    def get_ticketing_wallet(self, user_id: str, business_id: str) -> dict[str, Any]:
        wallet = self._object("oria_commerce_ticketing_wallet_get_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
        })
        if os.getenv("TICKETING_PAYMENT_ADAPTER", "manual").strip().lower() == "marzpay":
            wallet["payout_provider"] = "marzpay"
            wallet["payout_automatic"] = os.getenv("MARZPAY_PAYOUT_ENABLED", "false").strip().lower() == "true"
            wallet["payout_operators"] = ["airtel_money"]
        else:
            wallet["payout_provider"] = "manual"
            wallet["payout_automatic"] = False
            wallet["payout_operators"] = ["airtel_money", "moov_money"]
        return wallet

    @staticmethod
    def _marzpay_charge_raw(value: Any) -> int | None:
        if isinstance(value, dict):
            value = value.get("raw")
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def quote_ticketing_payout(
        self, amount: int, payout_operator: str, payout_phone: str,
    ) -> dict[str, Any]:
        try:
            requested_amount = int(amount)
        except (TypeError, ValueError) as exc:
            raise CommerceError(422, "Indique un montant de retrait valide.") from exc
        if requested_amount <= 0 or requested_amount > 100_000_000_000:
            raise CommerceError(422, "Le montant du retrait doit être supérieur à zéro.")

        operator = str(payout_operator or "").strip()
        phone = str(payout_phone or "").strip()
        mode = os.getenv("TICKETING_PAYMENT_ADAPTER", "manual").strip().lower()
        if mode == "marzpay":
            if operator != "airtel_money":
                raise CommerceError(422, "MarzPay ne documente actuellement que les retraits Airtel Money au Gabon.")
            if not re.fullmatch(r"\+241[0-9]{8}", phone):
                raise CommerceError(422, "Saisis un numéro Airtel Money gabonais au format +241XXXXXXXX.")
            try:
                quote = MarzPayClient().quote_send_money_charge(requested_amount, phone)
            except MarzPayError as exc:
                raise CommerceError(503, str(exc)) from exc
            quoted_amount = self._marzpay_charge_raw(quote.get("amount"))
            fee = self._marzpay_charge_raw(quote.get("charge"))
            total_debit = self._marzpay_charge_raw(quote.get("total_deduction"))
            if quoted_amount != requested_amount or fee is None or total_debit is None:
                raise CommerceError(503, "Le devis PAYOUT MarzPay est incomplet ou ne correspond pas au montant demandé.")
            if fee < 0 or total_debit != requested_amount + fee:
                raise CommerceError(503, "Le détail des frais PAYOUT MarzPay est incohérent.")
            return {
                "provider": "marzpay",
                "amount": requested_amount,
                "provider_fee_amount": fee,
                "total_debit_amount": total_debit,
                "currency": "XAF",
                "payout_operator": "airtel_money",
                "payout_phone": phone,
            }

        if operator not in {"airtel_money", "moov_money"}:
            raise CommerceError(422, "Choisis Airtel Money ou Moov Money pour le retrait.")
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
            raise CommerceError(422, "Saisis un numéro Mobile Money au format international (+241…).")
        return {
            "provider": "manual",
            "amount": requested_amount,
            "provider_fee_amount": 0,
            "total_debit_amount": requested_amount,
            "currency": "XAF",
            "payout_operator": operator,
            "payout_phone": phone,
        }

    def _create_marzpay_payout_request(
        self, user_id: str, business_id: str, amount: int, payout_phone: str,
        expected_provider_fee_amount: int | None = None,
        expected_total_debit_amount: int | None = None,
    ) -> dict[str, Any]:
        quote = self.quote_ticketing_payout(amount, "airtel_money", payout_phone)
        if expected_provider_fee_amount is None or expected_total_debit_amount is None:
            raise CommerceError(422, "Le devis des frais de retrait doit être confirmé avant le transfert.")
        if (
            int(expected_provider_fee_amount) != int(quote["provider_fee_amount"])
            or int(expected_total_debit_amount) != int(quote["total_debit_amount"])
        ):
            raise CommerceError(409, "Les frais de retrait ont changé. Actualisez le devis avant de confirmer.")
        callback_url = os.getenv("MARZPAY_WEBHOOK_URL", "").strip()
        if not callback_url.startswith("https://"):
            raise CommerceError(503, "L'URL HTTPS du webhook MarzPay n'est pas configurée côté serveur.")
        reference = str(uuid4())
        prepared = self._object("oria_commerce_ticketing_marzpay_payout_prepare_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_amount": quote["amount"],
            "p_provider_fee_amount": quote["provider_fee_amount"],
            "p_total_debit_amount": quote["total_debit_amount"],
            "p_payout_operator": "airtel_money",
            "p_payout_phone": quote["payout_phone"],
            "p_provider_reference": reference,
        })
        request = prepared.get("request") if isinstance(prepared.get("request"), dict) else {}
        request_id = _uuid(request.get("id"), "demande de retrait")
        client = MarzPayClient()
        try:
            response = client.send_money(
                amount=quote["amount"],
                phone_number=quote["payout_phone"],
                reference=reference,
                description="Reversement organisateur",
                callback_url=callback_url,
                metadata=[
                    {"payout_request_id": request_id},
                    {"business_id": _uuid(business_id, "entreprise")},
                ],
            )
            transaction = response.get("transaction") if isinstance(response.get("transaction"), dict) else {}
            transaction_uuid = transaction.get("uuid")
            if not transaction_uuid:
                raise MarzPayError("MarzPay n'a pas renvoyé l'identifiant du décaissement.")
            started = self._object("oria_commerce_ticketing_marzpay_payout_started_v1", {
                "p_provider_reference": reference,
                "p_provider_transaction_uuid": str(transaction_uuid),
            })
            return {
                "request": started,
                "available_balance": prepared.get("available_balance"),
                "provider": "marzpay",
                "automatic": True,
                "provider_fee_amount": quote["provider_fee_amount"],
                "total_debit_amount": quote["total_debit_amount"],
                "provider_status": str(transaction.get("status") or "processing"),
            }
        except MarzPayError as exc:
            try:
                if exc.definitive:
                    failed = self._object("oria_commerce_ticketing_marzpay_payout_failed_v1", {
                        "p_provider_reference": reference,
                        "p_failure_status": "failed",
                        "p_failure_note": str(exc)[:1000],
                    })
                    return {
                        "request": failed,
                        "available_balance": prepared.get("available_balance", 0) + quote["total_debit_amount"],
                        "provider": "marzpay",
                        "automatic": True,
                        "status": "failed",
                        "detail": str(exc),
                    }
                ambiguous = self._object("oria_commerce_ticketing_marzpay_payout_ambiguous_v1", {
                    "p_provider_reference": reference,
                    "p_admin_note": str(exc)[:1000],
                })
                return {
                    "request": ambiguous,
                    "available_balance": prepared.get("available_balance"),
                    "provider": "marzpay",
                    "automatic": True,
                    "status": "ambiguous",
                    "detail": "Le résultat du transfert est incertain. Le montant reste réservé pendant la vérification.",
                }
            except CommerceError:
                # A provider request may have been accepted before a transport or database error.
                # Never release funds or retry the send automatically in this state.
                return {
                    "request": request,
                    "available_balance": prepared.get("available_balance"),
                    "provider": "marzpay",
                    "automatic": True,
                    "status": "ambiguous",
                    "detail": "Le résultat du transfert est incertain. Le montant reste réservé pendant la vérification.",
                }
        except CommerceError as exc:
            # The API may have accepted Send Money even though the transaction UUID
            # could not be persisted. Keep the prepare reservation and reconcile by
            # the provider reference from the eventual signed webhook.
            try:
                request = self._object("oria_commerce_ticketing_marzpay_payout_ambiguous_v1", {
                    "p_provider_reference": reference,
                    "p_admin_note": str(exc)[:1000],
                })
            except CommerceError:
                pass
            return {
                "request": request,
                "available_balance": prepared.get("available_balance"),
                "provider": "marzpay",
                "automatic": True,
                "status": "ambiguous",
                "detail": "Le résultat du transfert est incertain. Le montant reste réservé pendant la vérification.",
            }

    def create_ticketing_payout_request(
        self,
        user_id: str,
        business_id: str,
        amount: int,
        payout_operator: str,
        payout_phone: str,
        expected_provider_fee_amount: int | None = None,
        expected_total_debit_amount: int | None = None,
    ) -> dict[str, Any]:
        try:
            requested_amount = int(amount)
        except (TypeError, ValueError) as exc:
            raise CommerceError(422, "Indique un montant de reversement valide.") from exc
        if requested_amount <= 0 or requested_amount > 100_000_000_000:
            raise CommerceError(422, "Le montant du reversement doit être supérieur à zéro.")
        operator = str(payout_operator or "").strip()
        phone = str(payout_phone or "").strip()
        if os.getenv("TICKETING_PAYMENT_ADAPTER", "manual").strip().lower() == "marzpay":
            if operator != "airtel_money":
                raise CommerceError(422, "MarzPay ne documente actuellement que les retraits Airtel Money au Gabon.")
            return self._create_marzpay_payout_request(
                user_id,business_id,requested_amount,phone,
                expected_provider_fee_amount,expected_total_debit_amount,
            )
        if operator not in {"airtel_money", "moov_money"}:
            raise CommerceError(422, "Choisis Airtel Money ou Moov Money pour le retrait.")
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
            raise CommerceError(422, "Saisis un numéro Mobile Money au format international (+241…).")
        return self._object("oria_commerce_ticketing_payout_request_create_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_amount": requested_amount,
            "p_payout_operator": operator,
            "p_payout_phone": phone,
        })

    def cancel_ticketing_payout_request(
        self, user_id: str, payout_request_id: str,
    ) -> dict[str, Any]:
        return self._object("oria_commerce_ticketing_payout_cancel_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_payout_request_id": _uuid(payout_request_id, "demande de reversement"),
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
