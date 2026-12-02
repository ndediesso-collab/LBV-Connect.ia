"""Per-business WhatsApp Cloud API connections for ORIA Commerce C3.2."""
from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from app.core.supabase import supabase
from app.services.oria_commerce_service import CommerceError, OriaCommerceService

logger = logging.getLogger("oria.whatsapp.connections")
commerce_service = OriaCommerceService(supabase)
TABLE = "oria_commerce_whatsapp_connections"


class WhatsAppConnectionError(RuntimeError):
    """Safe, user-facing WhatsApp connection failure."""


def _env(name: str, default: str = "") -> str:
    return str(os.getenv(name, default) or "").strip()


def graph_api_version() -> str:
    value = _env("ORIA_WHATSAPP_GRAPH_API_VERSION", "v27.0")
    return value if re.fullmatch(r"v[0-9]+\.[0-9]+", value) else "v27.0"


def public_signup_config() -> dict[str, str | bool]:
    app_id = _env("ORIA_WHATSAPP_META_APP_ID")
    config_id = _env("ORIA_WHATSAPP_META_CONFIG_ID")
    try:
        _fernet()
        encryption_ready = True
    except WhatsAppConnectionError:
        encryption_ready = False
    ready = bool(
        app_id and config_id and encryption_ready
        and _env("ORIA_WHATSAPP_APP_SECRET")
        and _env("ORIA_WHATSAPP_WEBHOOK_VERIFY_TOKEN")
        and _env("ORIA_WHATSAPP_SESSION_SECRET")
    )
    return {
        "ready": ready,
        "app_id": app_id,
        "config_id": config_id,
        "graph_version": graph_api_version(),
    }


def _fernet() -> Fernet:
    key = _env("ORIA_WHATSAPP_TOKEN_ENCRYPTION_KEY")
    if not key:
        raise WhatsAppConnectionError(
            "La connexion WhatsApp n'est pas encore disponible. Réessaie ultérieurement."
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise WhatsAppConnectionError("La connexion WhatsApp est momentanément indisponible.") from exc


def _encrypt_token(token: str) -> str:
    return _fernet().encrypt(token.encode("utf-8")).decode("ascii")


def _decrypt_token(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeEncodeError) as exc:
        logger.error("WhatsApp connection token could not be decrypted")
        raise WhatsAppConnectionError(
            "La connexion WhatsApp doit être rétablie. Contacte l'assistance ORIA."
        ) from exc


def _meta_request(
    method: str,
    path: str,
    *,
    token: str | None = None,
    params: Mapping[str, Any] | None = None,
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    url = f"https://graph.facebook.com/{graph_api_version()}/{path.lstrip('/')}"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = httpx.request(
            method.upper(), url, headers=headers, params=dict(params or {}),
            json=dict(payload) if payload is not None else None, timeout=25.0,
        )
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise WhatsAppConnectionError(
            "Meta n'est pas disponible pour le moment. Réessaie dans quelques instants."
        ) from exc
    if not isinstance(data, dict) or response.status_code >= 300 or data.get("error"):
        error = data.get("error") if isinstance(data, dict) else {}
        code = error.get("code") if isinstance(error, dict) else None
        logger.warning("Meta WhatsApp onboarding request failed (status=%s, code=%s)", response.status_code, code)
        raise WhatsAppConnectionError(
            "Meta n'a pas pu terminer la connexion WhatsApp. Vérifie les autorisations de ton compte puis réessaie."
        )
    return data


def _validate_id(value: object, label: str) -> str:
    result = str(value or "").strip()
    if not re.fullmatch(r"[0-9]{5,32}", result):
        raise HTTPException(422, f"Informations WhatsApp invalides ({label}).")
    return result


def _check_owner_resources(owner_user_id: str, business_id: str, assistant_id: str) -> dict[str, Any]:
    from app.services.oria_assistant_service import _pack_wallet, get_owner_assistant

    try:
        context = commerce_service.get_context(owner_user_id, business_id)
    except CommerceError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc

    member = context.get("member") if isinstance(context, dict) else None
    # The RPC returns the business columns at the top level and membership under "member".
    if not isinstance(member, dict) or member.get("role") != "owner" or member.get("status") != "active":
        raise HTTPException(403, "Seul le propriétaire de l'entreprise peut connecter WhatsApp.")
    if str(context.get("owner_user_id") or "") != owner_user_id:
        raise HTTPException(403, "Cette entreprise n'appartient pas à ton compte ORIA.")

    _pack_wallet(owner_user_id)
    assistant = get_owner_assistant(owner_user_id, assistant_id)
    if assistant.get("archived_at") is not None or not assistant.get("is_public"):
        raise HTTPException(409, "Publie d'abord cet assistant pour le connecter à WhatsApp.")
    return assistant


def _public_row(row: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    status = str(row.get("status") or "disconnected")
    return {
        "connected": status == "connected",
        "status": status,
        "display_phone_number": row.get("display_phone_number"),
        "verified_name": row.get("verified_name"),
        "assistant_id": row.get("assistant_id"),
        "business_id": row.get("business_id"),
        "is_on_biz_app": bool(row.get("is_on_biz_app")),
        "connected_at": row.get("connected_at"),
    }



def _is_token_expired(row: Mapping[str, Any]) -> bool:
    raw = row.get("token_expires_at")
    if not raw:
        return False
    try:
        expires = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires <= datetime.now(timezone.utc)
    except ValueError:
        return True


def _deactivate_expired_connection(row: Mapping[str, Any]) -> None:
    connection_id = str(row.get("id") or "")
    if not connection_id:
        return
    current_status = str(row.get("status") or "")
    if current_status not in {"connected", "pending_pin"}:
        return
    try:
        supabase.table(TABLE).update({
            "status": "disconnected",
            "access_token_encrypted": "",
            "connected_at": None,
        }).eq("id", connection_id).eq("status", current_status).execute()
    except Exception:
        logger.exception("Failed to deactivate expired WhatsApp connection")


def get_owner_connection(owner_user_id: str, business_id: str) -> dict[str, Any] | None:
    response = (
        supabase.table(TABLE).select(
            "id,owner_user_id,business_id,assistant_id,messaging_account_id,phone_number_id,"
            "meta_business_id,display_phone_number,verified_name,access_token_encrypted,"
            "token_expires_at,is_on_biz_app,status,connected_at,created_at,updated_at"
        ).eq("owner_user_id", owner_user_id).eq("business_id", business_id).limit(1).execute()
    )
    rows = getattr(response, "data", None)
    row = rows[0] if isinstance(rows, list) and rows else None
    if not isinstance(row, dict):
        return None
    if row.get("status") in {"connected", "pending_pin"} and _is_token_expired(row):
        _deactivate_expired_connection(row)
        return {**row, "status": "disconnected", "access_token_encrypted": ""}
    return row


def get_connection_for_phone(phone_number_id: str) -> dict[str, Any] | None:
    response = (
        supabase.table(TABLE).select(
            "id,owner_user_id,business_id,assistant_id,messaging_account_id,phone_number_id,"
            "access_token_encrypted,is_on_biz_app,status,token_expires_at"
        ).eq("phone_number_id", phone_number_id).eq("status", "connected").limit(1).execute()
    )
    rows = getattr(response, "data", None)
    row = rows[0] if isinstance(rows, list) and rows else None
    if not isinstance(row, dict):
        return None
    if _is_token_expired(row):
        _deactivate_expired_connection(row)
        return None
    return {**row, "access_token": _decrypt_token(str(row.get("access_token_encrypted") or ""))}


def get_connection_for_business(business_id: str) -> dict[str, Any] | None:
    response = (
        supabase.table(TABLE).select(
            "id,owner_user_id,business_id,assistant_id,messaging_account_id,phone_number_id,"
            "access_token_encrypted,is_on_biz_app,status,token_expires_at"
        ).eq("business_id", business_id).eq("status", "connected").limit(1).execute()
    )
    rows = getattr(response, "data", None)
    row = rows[0] if isinstance(rows, list) and rows else None
    if not isinstance(row, dict):
        return None
    if _is_token_expired(row):
        _deactivate_expired_connection(row)
        return None
    return {**row, "access_token": _decrypt_token(str(row.get("access_token_encrypted") or ""))}


def start_embedded_signup(
    *,
    owner_user_id: str,
    business_id: str,
    assistant_id: str,
    code: str,
    phone_number_id: str,
    messaging_account_id: str,
    meta_business_id: str | None,
    is_on_biz_app: bool,
) -> dict[str, Any]:
    if not _env("ORIA_WHATSAPP_META_APP_ID") or not _env("ORIA_WHATSAPP_APP_SECRET"):
        raise HTTPException(503, "La connexion WhatsApp n'est pas encore disponible.")
    _fernet()  # Fail before exchanging the short-lived signup code.
    assistant = _check_owner_resources(owner_user_id, business_id, assistant_id)
    phone_id = _validate_id(phone_number_id, "numéro")
    messaging_id = _validate_id(messaging_account_id, "compte")
    business_meta_id = _validate_id(meta_business_id, "entreprise Meta") if meta_business_id else None
    clean_code = str(code or "").strip()
    if not clean_code or len(clean_code) > 4096:
        raise HTTPException(422, "La connexion Meta a expiré. Recommence.")
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", assistant_id):
        raise HTTPException(422, "Assistant ORIA invalide.")

    # Meta requires the short-lived code to be exchanged server-to-server immediately.
    exchange = _meta_request(
        "GET", "oauth/access_token",
        params={
            "client_id": _env("ORIA_WHATSAPP_META_APP_ID"),
            "client_secret": _env("ORIA_WHATSAPP_APP_SECRET"),
            "code": clean_code,
        },
    )
    token = str(exchange.get("access_token") or "").strip()
    if not token:
        raise WhatsAppConnectionError("Meta n'a pas retourné l'autorisation WhatsApp.")
    if isinstance(exchange.get("expires_in"), (int, float)) and int(exchange["expires_in"]) <= 0:
        raise WhatsAppConnectionError("Meta a retourné une autorisation déjà expirée. Recommence la connexion.")
    expires_in = exchange.get("expires_in")
    token_expires_at = None
    try:
        if expires_in is not None:
            token_expires_at = (datetime.now(timezone.utc) + timedelta(seconds=max(0, int(expires_in)))).isoformat()
    except (TypeError, ValueError):
        token_expires_at = None

    # Do not trust phone_number_id supplied by the browser on its own.
    # Verify that the exchanged business token can see this phone under the
    # Messaging Account selected during Embedded Signup before subscribing ORIA.
    phone_listing = _meta_request(
        "GET", f"{messaging_id}/phone_numbers",
        token=token,
        params={"fields": "id,display_phone_number,verified_name", "limit": 100},
    )
    phone_rows = phone_listing.get("data")
    phone_info = next(
        (item for item in phone_rows if isinstance(item, dict) and str(item.get("id")) == phone_id),
        None,
    ) if isinstance(phone_rows, list) else None
    if not isinstance(phone_info, dict):
        raise HTTPException(
            403,
            "Meta n'a pas confirmé que ce numéro appartient au compte WhatsApp sélectionné.",
        )

    # Subscribe ORIA's Meta app to the customer's Messaging Account only after
    # the phone-to-account relationship has been verified.
    _meta_request("POST", f"{messaging_id}/subscribed_apps", token=token)

    current = get_owner_connection(owner_user_id, business_id)
    payload = {
        "owner_user_id": owner_user_id,
        "business_id": business_id,
        "assistant_id": str(assistant["id"]),
        "messaging_account_id": messaging_id,
        "phone_number_id": phone_id,
        "meta_business_id": business_meta_id,
        "display_phone_number": str(phone_info.get("display_phone_number") or "") or None,
        "verified_name": str(phone_info.get("verified_name") or "") or None,
        "access_token_encrypted": _encrypt_token(token),
        "token_expires_at": token_expires_at,
        "is_on_biz_app": bool(is_on_biz_app),
        "status": "connected" if is_on_biz_app else "pending_pin",
        "connected_at": datetime.now(timezone.utc).isoformat() if is_on_biz_app else None,
    }
    try:
        query = supabase.table(TABLE)
        if current and current.get("id"):
            saved = query.update(payload).eq("id", str(current["id"])).execute()
        else:
            saved = query.insert(payload).execute()
        rows = getattr(saved, "data", None)
        if not isinstance(rows, list) or not rows:
            raise RuntimeError("Connection row not returned by Supabase.")
        row = rows[0]
    except Exception as exc:
        logger.exception("Could not persist WhatsApp connection for owner %s", owner_user_id)
        raise HTTPException(
            409,
            "Ce numéro WhatsApp ou cet assistant est déjà associé à une autre entreprise ORIA.",
        ) from exc

    return {
        **(_public_row(row) or {}),
        "requires_pin": not is_on_biz_app,
        "message": (
            "WhatsApp est connecté à ton entreprise."
            if is_on_biz_app
            else "Un dernier réglage de sécurité est nécessaire pour activer ce numéro."
        ),
    }


def complete_phone_registration(
    *, owner_user_id: str, business_id: str, pin: str
) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9]{6}", str(pin or "")):
        raise HTTPException(422, "Choisis un code de sécurité à 6 chiffres.")
    row = get_owner_connection(owner_user_id, business_id)
    if not row or row.get("status") != "pending_pin":
        raise HTTPException(409, "Aucune connexion WhatsApp en attente de finalisation.")
    token = _decrypt_token(str(row.get("access_token_encrypted") or ""))
    _meta_request(
        "POST", f"{row['phone_number_id']}/register", token=token,
        payload={"messaging_product": "whatsapp", "pin": str(pin)},
    )
    response = (
        supabase.table(TABLE)
        .update({"status": "connected", "connected_at": datetime.now(timezone.utc).isoformat()})
        .eq("id", str(row["id"])).eq("owner_user_id", owner_user_id).execute()
    )
    rows = getattr(response, "data", None)
    updated = rows[0] if isinstance(rows, list) and rows else None
    if not isinstance(updated, dict):
        raise HTTPException(503, "WhatsApp a été activé, mais ORIA n'a pas pu actualiser son état.")
    return _public_row(updated) or {}


def disconnect_owner_connection(*, owner_user_id: str, business_id: str) -> dict[str, Any]:
    row = get_owner_connection(owner_user_id, business_id)
    if not row:
        return {"connected": False, "status": "disconnected"}
    if row.get("status") in {"connected", "pending_pin"} and row.get("access_token_encrypted"):
        token = _decrypt_token(str(row.get("access_token_encrypted") or ""))
        try:
            _meta_request("DELETE", f"{row['messaging_account_id']}/subscribed_apps", token=token)
        except WhatsAppConnectionError:
            # Do not claim the connection is disconnected if Meta still sends events.
            raise
    response = (
        supabase.table(TABLE)
        .update({"status": "disconnected", "access_token_encrypted": "", "connected_at": None})
        .eq("id", str(row["id"])).eq("owner_user_id", owner_user_id).execute()
    )
    rows = getattr(response, "data", None)
    if not isinstance(rows, list) or not rows:
        raise HTTPException(503, "Impossible de finaliser la déconnexion WhatsApp.")
    return {"connected": False, "status": "disconnected"}


def public_connection_status(owner_user_id: str, business_id: str) -> dict[str, Any]:
    return _public_row(get_owner_connection(owner_user_id, business_id)) or {
        "connected": False, "status": "disconnected", "business_id": business_id,
    }
