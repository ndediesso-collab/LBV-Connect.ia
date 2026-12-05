"""ORIA Commerce C2 CRM rules and private Supabase RPC access."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Mapping
from uuid import UUID

from app.services.oria_commerce_service import CommerceError


CHANNELS = {
    "manual", "web", "whatsapp", "instagram", "tiktok",
    "phone", "email", "in_person", "other",
}
IDENTITY_TYPES = {"email", "phone", "handle", "external_id"}
CUSTOMER_STATUSES = {"lead", "customer", "inactive", "archived"}
ACTIVITY_TYPES = {"note", "call", "email", "message", "meeting", "request", "other"}
DIRECTIONS = {"inbound", "outbound", "internal"}


def _uuid(value: object, field: str) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise CommerceError(422, f"Identifiant {field} invalide.") from exc


def normalize_identity(identity_type: str, value: str) -> tuple[str, str]:
    if identity_type not in IDENTITY_TYPES:
        raise CommerceError(422, "Type d’identité client invalide.")
    display = value.strip()
    if not display or len(display) > 320:
        raise CommerceError(422, "Identité client invalide.")
    if identity_type == "email":
        normalized = display.lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized):
            raise CommerceError(422, "Adresse e-mail invalide.")
    elif identity_type == "phone":
        normalized = display
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", normalized):
            raise CommerceError(422, "Téléphone au format international E.164 requis.")
    elif identity_type == "handle":
        normalized = display.lower()
    else:
        normalized = display
    return display, normalized


class OriaCommerceCustomerService:
    """All customer access is tenant-scoped through locked-down SECURITY DEFINER RPCs."""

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
                raise CommerceError(404, "Ressource CRM introuvable.") from exc
            if code == "23505":
                raise CommerceError(409, "Cette identité existe déjà sur ce canal.") from exc
            if code in {"22023", "22001", "23502"}:
                raise CommerceError(422, "Les données CRM fournies sont invalides.") from exc
            if code == "55000":
                raise CommerceError(409, "Cette entreprise ou cette fiche client est archivée.") from exc
            raise CommerceError(503, "Le service CRM est temporairement indisponible.") from exc
        if data is None:
            raise CommerceError(503, "Réponse RPC CRM invalide.")
        return data

    def _object_rpc(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        data = self._rpc(name, params)
        if isinstance(data, list) and len(data) == 1:
            data = data[0]
        if not isinstance(data, dict):
            raise CommerceError(503, "Réponse objet CRM invalide.")
        return data

    def _list_rpc(self, name: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = self._rpc(name, params)
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise CommerceError(503, "Réponse de liste CRM invalide.")
        return data

    def create_customer(self, user_id: str, business_id: str,
                        fields: Mapping[str, Any]) -> dict[str, Any]:
        channel = fields.get("source_channel", "manual")
        if channel not in CHANNELS:
            raise CommerceError(422, "Canal d’origine invalide.")

        # Optional form fields arrive as empty strings from the browser.
        # Normalize them to NULL before calling SQL: company_name has a
        # non-empty constraint whenever it is not NULL.
        company_name = fields.get("company_name")
        if company_name is not None:
            company_name = str(company_name).strip() or None

        notes = fields.get("notes")
        if notes is not None:
            notes = str(notes).strip() or None

        return self._object_rpc("oria_commerce_customer_create_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_display_name": str(fields["display_name"]).strip(),
            "p_company_name": company_name,
            "p_notes": notes,
            "p_source_channel": channel,
        })

    def list_customers(self, user_id: str, business_id: str, *,
                       search: str | None, status: str | None,
                       limit: int, offset: int) -> list[dict[str, Any]]:
        if status is not None and status not in CUSTOMER_STATUSES:
            raise CommerceError(422, "Filtre de statut client invalide.")
        if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
            raise CommerceError(422, "Pagination CRM invalide.")
        cleaned_search = search.strip() if search is not None else None
        if cleaned_search == "":
            cleaned_search = None
        if cleaned_search is not None and len(cleaned_search) > 120:
            raise CommerceError(422, "Recherche client trop longue.")
        return self._list_rpc("oria_commerce_customer_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_search": cleaned_search,
            "p_status": status,
            "p_limit": limit,
            "p_offset": offset,
        })

    def get_customer(self, user_id: str, business_id: str, customer_id: str) -> dict[str, Any]:
        return self._object_rpc("oria_commerce_customer_get_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_customer_id": _uuid(customer_id, "client"),
        })

    def update_customer(self, user_id: str, business_id: str, customer_id: str,
                        fields: Mapping[str, Any]) -> dict[str, Any]:
        allowed = {"display_name", "company_name", "notes", "status"}
        if not fields or set(fields) - allowed:
            raise CommerceError(422, "Aucun champ CRM valide à modifier.")
        status = fields.get("status")
        if "status" in fields and (status is None or status not in CUSTOMER_STATUSES):
            raise CommerceError(422, "Statut client invalide.")
        if "display_name" in fields and (
            fields["display_name"] is None or not str(fields["display_name"]).strip()
        ):
            raise CommerceError(422, "Nom du client invalide.")
        return self._object_rpc("oria_commerce_customer_update_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_customer_id": _uuid(customer_id, "client"),
            "p_set_display_name": "display_name" in fields,
            "p_display_name": fields.get("display_name"),
            "p_set_company_name": "company_name" in fields,
            "p_company_name": fields.get("company_name"),
            "p_set_notes": "notes" in fields,
            "p_notes": fields.get("notes"),
            "p_set_status": "status" in fields,
            "p_status": status,
        })

    def add_identity(self, user_id: str, business_id: str, customer_id: str, *,
                     channel: str, identity_type: str, value: str,
                     is_primary: bool) -> dict[str, Any]:
        if channel not in CHANNELS:
            raise CommerceError(422, "Canal d’identité invalide.")
        display, normalized = normalize_identity(identity_type, value)
        return self._object_rpc("oria_commerce_customer_identity_add_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_customer_id": _uuid(customer_id, "client"),
            "p_channel": channel,
            "p_identity_type": identity_type,
            # SQL derives the normalized key and stores this original display value.
            "p_value": display,
            "p_is_primary": bool(is_primary),
        })

    def update_identity(self, user_id: str, business_id: str, customer_id: str,
                        identity_id: str, *, channel: str, identity_type: str,
                        value: str, is_primary: bool) -> dict[str, Any]:
        if channel not in CHANNELS:
            raise CommerceError(422, "Canal d'identité invalide.")
        display, _normalized = normalize_identity(identity_type, value)
        return self._object_rpc("oria_commerce_customer_identity_update_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_customer_id": _uuid(customer_id, "client"),
            "p_identity_id": _uuid(identity_id, "coordonnée"),
            "p_channel": channel,
            "p_identity_type": identity_type,
            "p_value": display,
            "p_is_primary": bool(is_primary),
        })

    def delete_identity(self, user_id: str, business_id: str, customer_id: str,
                        identity_id: str) -> dict[str, Any]:
        return self._object_rpc("oria_commerce_customer_identity_delete_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_customer_id": _uuid(customer_id, "client"),
            "p_identity_id": _uuid(identity_id, "coordonnée"),
        })

    def list_activities(self, user_id: str, business_id: str, customer_id: str, *,
                        limit: int, offset: int) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
            raise CommerceError(422, "Pagination de l’historique invalide.")
        return self._list_rpc("oria_commerce_customer_activities_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_customer_id": _uuid(customer_id, "client"),
            "p_limit": limit,
            "p_offset": offset,
        })

    def create_activity(self, user_id: str, business_id: str, customer_id: str,
                        fields: Mapping[str, Any]) -> dict[str, Any]:
        activity_type = fields["activity_type"]
        channel = fields.get("channel")
        direction = fields.get("direction", "internal")
        if activity_type not in ACTIVITY_TYPES:
            raise CommerceError(422, "Type d’interaction invalide.")
        if channel is not None and channel not in CHANNELS:
            raise CommerceError(422, "Canal d’interaction invalide.")
        if direction not in DIRECTIONS:
            raise CommerceError(422, "Sens de l’interaction invalide.")
        subject = fields.get("subject")
        content = fields.get("content")
        if not (str(subject or "").strip() or str(content or "").strip()):
            raise CommerceError(422, "Ajoutez un objet ou un contenu à l’interaction.")
        occurred_at = fields.get("occurred_at")
        if isinstance(occurred_at, datetime):
            occurred_at = occurred_at.isoformat()
        return self._object_rpc("oria_commerce_customer_activity_create_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_customer_id": _uuid(customer_id, "client"),
            "p_activity_type": activity_type,
            "p_channel": channel,
            "p_direction": direction,
            "p_subject": subject,
            "p_content": content,
            "p_occurred_at": occurred_at,
        })
