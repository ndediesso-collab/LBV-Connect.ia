"""ORIA Commerce business rules and private Supabase RPC access."""
from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any, Mapping
from uuid import UUID


class CommerceError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class CommerceAuthenticationError(RuntimeError):
    pass


def verify_supabase_access_token(supabase_client: Any, authorization: str | None) -> str:
    """Resolve identity from a verified Supabase access token, never a supplied user id."""
    if not authorization:
        raise CommerceAuthenticationError("Bearer token required.")
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise CommerceAuthenticationError("Bearer token required.")
    try:
        result = supabase_client.auth.get_user(parts[1].strip())
        user = getattr(result, "user", None)
        return str(UUID(str(getattr(user, "id", ""))))
    except Exception as exc:
        raise CommerceAuthenticationError("Invalid Supabase session.") from exc


def _uuid(value: object, field: str) -> str:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise CommerceError(422, f"Identifiant {field} invalide.") from exc


def normalize_contact(contact_type: str, value: str) -> str:
    cleaned = value.strip()
    if contact_type == "email":
        cleaned = cleaned.lower()
        if len(cleaned) > 320 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", cleaned):
            raise CommerceError(422, "Adresse e-mail invalide.")
        return cleaned
    if contact_type == "phone":
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", cleaned):
            raise CommerceError(422, "Téléphone au format international E.164 requis.")
        return cleaned
    raise CommerceError(422, "Type de contact invalide.")


class OriaCommerceService:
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
                raise CommerceError(404, "Ressource Commerce introuvable.") from exc
            if code == "23505":
                raise CommerceError(409, "Cette opération entre en conflit avec l’état Commerce actuel.") from exc
            if code in {"22023", "22001"}:
                raise CommerceError(422, "Les données Commerce fournies sont invalides.") from exc
            if code == "55000":
                raise CommerceError(409, "Cette entreprise est archivée et en lecture seule.") from exc
            raise CommerceError(503, "Le service Commerce est temporairement indisponible.") from exc
        if data is None:
            raise CommerceError(503, "Réponse RPC Commerce invalide.")
        return data

    def _object_rpc(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        data = self._rpc(name, params)
        if isinstance(data, list) and len(data) == 1:
            data = data[0]
        if not isinstance(data, dict):
            raise CommerceError(503, "Réponse RPC Commerce invalide.")
        return data

    def create_business(self, user_id: str, fields: Mapping[str, Any]) -> dict[str, Any]:
        return self._object_rpc("oria_commerce_create_business_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_name": fields["name"].strip(),
            "p_legal_name": fields.get("legal_name"),
            "p_description": fields.get("description"),
            "p_business_type": fields.get("business_type"),
            "p_country_code": fields["country_code"].strip().upper(),
            "p_currency": fields["currency"].strip().upper(),
            "p_timezone": fields["timezone"].strip(),
        })

    def update_business(self, user_id: str, business_id: str,
                        fields: Mapping[str, Any]) -> dict[str, Any]:
        allowed = {"name", "description", "business_type", "country_code", "currency", "timezone"}
        if not fields or set(fields) - allowed:
            raise CommerceError(422, "Aucune information d'activité valide à modifier.")
        current = self.get_context(user_id, business_id)
        merged = {key: fields.get(key, current.get(key)) for key in allowed}
        name = str(merged["name"] or "").strip()
        if not name:
            raise CommerceError(422, "Le nom de l'activité est obligatoire.")
        country_code = str(merged["country_code"] or "").strip().upper()
        currency = str(merged["currency"] or "").strip().upper()
        timezone = str(merged["timezone"] or "").strip()
        business_type = str(merged["business_type"] or "").strip() or None
        description = str(merged["description"] or "").strip() or None
        if business_type is not None and len(business_type) > 80:
            raise CommerceError(422, "Le secteur d'activité ne peut pas dépasser 80 caractères.")
        if description is not None and len(description) > 2000:
            raise CommerceError(422, "La description ne peut pas dépasser 2 000 caractères.")
        return self._object_rpc("oria_commerce_activity_update_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "activité"),
            "p_name": name,
            "p_description": description,
            "p_business_type": business_type,
            "p_country_code": country_code,
            "p_currency": currency,
            "p_timezone": timezone,
        })

    def list_businesses(self, user_id: str) -> list[dict[str, Any]]:
        data = self._rpc("oria_commerce_list_businesses_v1", {"p_user_id": _uuid(user_id, "utilisateur")})
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise CommerceError(503, "Réponse de liste Commerce invalide.")
        return data

    def list_assistant_requests(
        self, user_id: str, business_id: str, *,
        status: str | None = None, limit: int = 25, offset: int = 0,
        search: str | None = None, assistant_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if status not in {
            None, "pending", "new", "in_progress", "treated", "cancelled",
            "in_verification", "information_requested", "accepted",
            "payment_pending", "paid", "rejected", "expired",
        }:
            raise CommerceError(422, "Statut de demande assistant invalide.")
        if not 1 <= int(limit) <= 100 or not 0 <= int(offset) <= 100000:
            raise CommerceError(422, "Pagination des demandes assistant invalide.")
        term = str(search or "").strip()
        if len(term) > 120:
            raise CommerceError(422, "La recherche est limitée à 120 caractères.")
        data = self._rpc("oria_commerce_assistant_requests_list_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_status": status,
            "p_limit": int(limit),
            "p_offset": int(offset),
            "p_search": term or None,
            "p_assistant_id": _uuid(assistant_id, "assistant") if assistant_id else None,
        })
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise CommerceError(503, "Réponse de liste des demandes assistant invalide.")

        # Keep the existing Assistant email notification queue as the source of
        # delivery state. It is optional metadata: a queue/schema incident must
        # not hide the already saved Commerce requests.
        request_ids = [str(row["id"]) for row in data if row.get("id")]
        if request_ids:
            try:
                response = (
                    self.client.table("oria_assistant_email_outbox")
                    .select("request_id,status,attempt_count,sent_at,last_error")
                    .in_("request_id", request_ids)
                    .execute()
                )
                email_rows = getattr(response, "data", None) or []
                email_map = {
                    str(item["request_id"]): {
                        "status": item.get("status"),
                        "attempt_count": item.get("attempt_count") or 0,
                        "sent_at": item.get("sent_at"),
                        "last_error": item.get("last_error"),
                    }
                    for item in email_rows
                    if isinstance(item, dict) and item.get("request_id")
                }
                for row in data:
                    row["email_delivery"] = email_map.get(str(row.get("id")))
            except Exception:
                for row in data:
                    row["email_delivery"] = None

        # The phase 6 workflow is returned separately from the legacy request status.
        for row in data:
            workflow_status = row.get("workflow_status") or "new"
            row["workflow"] = {
                "request_id": row.get("id"),
                "workflow_status": workflow_status,
                "owner_message": row.get("owner_message"),
                "rejection_reason": row.get("rejection_reason"),
                "payment_amount": row.get("payment_amount"),
                "currency": row.get("currency"),
                "payment_instructions": row.get("payment_instructions"),
                "payment_due_at": row.get("payment_due_at"),
                "accepted_at": row.get("accepted_at"),
                "payment_method": row.get("payment_method"),
                "payment_reference": row.get("payment_reference"),
                "payer_name": row.get("payer_name"),
                "payer_phone": row.get("payer_phone"),
                "payment_submitted_at": row.get("payment_submitted_at"),
                "payment_confirmed_at": row.get("payment_confirmed_at"),
                "payment_confirmed_by_user_id": row.get("payment_confirmed_by_user_id"),
            }
        return data

    def get_context(self, user_id: str, business_id: str) -> dict[str, Any]:
        return self._object_rpc("oria_commerce_get_context_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
        })

    def list_members(self, user_id: str, business_id: str) -> list[dict[str, Any]]:
        data = self._rpc("oria_commerce_list_members_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
        })
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise CommerceError(503, "Réponse de liste des membres invalide.")
        return data

    def issue_invitation(self, user_id: str, business_id: str, *, contact_type: str,
                         contact: str, role: str, expires_in_seconds: int) -> dict[str, Any]:
        if role not in {"admin", "operator", "reader"}:
            raise CommerceError(422, "Le rôle owner ne peut pas être attribué par invitation.")
        normalized = normalize_contact(contact_type, contact)
        secret = secrets.token_urlsafe(32)
        row = self._object_rpc("oria_commerce_issue_invitation_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_contact_type": contact_type,
            "p_contact_normalized": normalized,
            "p_secret_sha256": hashlib.sha256(secret.encode("utf-8")).hexdigest(),
            "p_role": role,
            "p_expires_in_seconds": expires_in_seconds,
        })
        if "secret_sha256" in row:
            raise CommerceError(503, "La réponse d’invitation contient un champ privé inattendu.")
        return {"invitation": row, "secret": secret}

    def accept_invitation(self, user_id: str, secret: str) -> dict[str, Any]:
        if not secret or len(secret) < 32 or len(secret) > 256:
            raise CommerceError(422, "Secret d’invitation invalide.")
        result = self._object_rpc("oria_commerce_accept_invitation_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_secret_sha256": hashlib.sha256(secret.encode("utf-8")).hexdigest(),
        })
        if result.get("status") == "expired":
            raise CommerceError(410, "Cette invitation a expiré.")
        return result

    def revoke_invitation(self, user_id: str, business_id: str, invitation_id: str) -> dict[str, Any]:
        return self._object_rpc("oria_commerce_revoke_invitation_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_invitation_id": _uuid(invitation_id, "invitation"),
        })

    def update_member(self, user_id: str, business_id: str, member_id: str,
                      *, role: str | None, status: str | None) -> dict[str, Any]:
        if role is not None and role not in {"admin", "operator", "reader"}:
            raise CommerceError(422, "Le rôle owner ne peut pas être attribué.")
        if status is not None and status not in {"active", "suspended", "revoked"}:
            raise CommerceError(422, "Statut de membre invalide.")
        return self._object_rpc("oria_commerce_update_member_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
            "p_member_id": _uuid(member_id, "membre"),
            "p_role": role,
            "p_status": status,
        })

    def archive_business(self, user_id: str, business_id: str) -> dict[str, Any]:
        return self._object_rpc("oria_commerce_archive_business_v1", {
            "p_user_id": _uuid(user_id, "utilisateur"),
            "p_business_id": _uuid(business_id, "entreprise"),
        })