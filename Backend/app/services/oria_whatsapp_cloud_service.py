"""WhatsApp Cloud API transport and ORIA Assistant bridge.

The WhatsApp webhook reuses the same assistant conversation, billing, request
confirmation and owner-notification pipeline as the public ORIA Assistant page.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import uuid
from typing import Any, Mapping

import httpx
from fastapi import HTTPException

logger = logging.getLogger("oria.whatsapp.cloud")


class WhatsAppCloudError(RuntimeError):
    """A sanitized WhatsApp Cloud API integration error."""


def _env(name: str, default: str = "") -> str:
    return str(os.getenv(name, default) or "").strip()


def graph_api_version() -> str:
    value = _env("ORIA_WHATSAPP_GRAPH_API_VERSION", "v27.0")
    return value if re.fullmatch(r"v[0-9]+\.[0-9]+", value) else "v27.0"


def whatsapp_cloud_ready() -> bool:
    return bool(_env("ORIA_WHATSAPP_ACCESS_TOKEN") and _env("ORIA_WHATSAPP_PHONE_NUMBER_ID"))


def whatsapp_webhook_ready() -> bool:
    # One ORIA Meta app receives webhooks for many customer messaging accounts.
    # Customer access tokens and phone_number_ids are resolved from Supabase.
    return bool(
        _env("ORIA_WHATSAPP_APP_SECRET")
        and _env("ORIA_WHATSAPP_WEBHOOK_VERIFY_TOKEN")
        and _env("ORIA_WHATSAPP_SESSION_SECRET")
        and _env("ORIA_WHATSAPP_TOKEN_ENCRYPTION_KEY")
    )


def verify_webhook_signature(raw_body: bytes, signature: str | None, app_secret: str) -> bool:
    if not raw_body or not signature or not app_secret:
        return False
    expected = "sha256=" + hmac.new(
        app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def normalize_whatsapp_recipient(value: str) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    # ORIA's initial ticketing market is Gabon. Accept the common local format
    # (e.g. 077xxxxxx) and convert it to an international destination.
    default_country = re.sub(r"\D", "", _env("ORIA_WHATSAPP_DEFAULT_COUNTRY_CODE", "241"))
    if digits.startswith("0") and 8 <= len(digits) <= 10 and 1 <= len(default_country) <= 4:
        digits = default_country + digits
    if not 8 <= len(digits) <= 15 or digits.startswith("0"):
        raise WhatsAppCloudError("Le numéro WhatsApp du client doit être au format international.")
    return digits
def _graph_url(path: str) -> str:
    return f"https://graph.facebook.com/{graph_api_version()}/{path.lstrip('/')}"


def _graph_headers(access_token: str | None = None) -> dict[str, str]:
    token = str(access_token or _env("ORIA_WHATSAPP_ACCESS_TOKEN") or "").strip()
    if not token:
        raise WhatsAppCloudError("La connexion WhatsApp Cloud API de cette entreprise est indisponible.")
    return {"Authorization": f"Bearer {token}"}


def _graph_json(
    path: str, payload: Mapping[str, Any], *, access_token: str | None = None
) -> dict[str, Any]:
    try:
        response = httpx.post(
            _graph_url(path),
            headers={**_graph_headers(access_token), "Content-Type": "application/json"},
            json=dict(payload),
            timeout=25.0,
        )
    except httpx.HTTPError as exc:
        raise WhatsAppCloudError("Impossible de joindre WhatsApp Cloud API.") from exc
    try:
        data = response.json()
    except ValueError:
        data = {}
    if response.status_code >= 300 or not isinstance(data, dict) or data.get("error"):
        error = data.get("error") if isinstance(data, dict) else {}
        code = error.get("code") if isinstance(error, dict) else None
        logger.warning("WhatsApp Graph API rejected a message (http=%s, code=%s)", response.status_code, code)
        raise WhatsAppCloudError("WhatsApp n'a pas accepté le message. Vérifie le numéro, le jeton et le modèle Meta.")
    return data


def send_whatsapp_text(
    recipient: str,
    text: str,
    *,
    phone_number_id: str | None = None,
    access_token: str | None = None,
) -> str:
    to = normalize_whatsapp_recipient(recipient)
    number_id = phone_number_id or _env("ORIA_WHATSAPP_PHONE_NUMBER_ID")
    if not number_id:
        raise WhatsAppCloudError("Aucun numéro WhatsApp n'est associé à cette entreprise.")
    data = _graph_json(f"{number_id}/messages", {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": False, "body": str(text or "")[:4096]},
    }, access_token=access_token)
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list) or not messages or not messages[0].get("id"):
        raise WhatsAppCloudError("WhatsApp n'a pas retourné d'identifiant de message.")
    return str(messages[0]["id"])


def send_whatsapp_pdf(
    recipient: str,
    pdf_bytes: bytes,
    filename: str,
    caption: str,
    *,
    phone_number_id: str | None = None,
    access_token: str | None = None,
) -> dict[str, str]:
    """Upload a PDF and deliver it as a document message or approved template.

    For proactive delivery outside a customer-service window, configure an
    approved utility template with a DOCUMENT header and three BODY variables:
    buyer name, event name, and order reference.
    """
    to = normalize_whatsapp_recipient(recipient)
    number_id = phone_number_id or _env("ORIA_WHATSAPP_PHONE_NUMBER_ID")
    if not number_id or not pdf_bytes:
        raise WhatsAppCloudError("WhatsApp Cloud API ou fichier PDF indisponible.")
    graph_headers = _graph_headers(access_token)
    try:
        upload = httpx.post(
            _graph_url(f"{number_id}/media"),
            headers=graph_headers,
            data={"messaging_product": "whatsapp", "type": "application/pdf"},
            files={"file": (filename, pdf_bytes, "application/pdf")},
            timeout=45.0,
        )
    except httpx.HTTPError as exc:
        raise WhatsAppCloudError("Impossible de téléverser le billet vers WhatsApp.") from exc
    try:
        media_data = upload.json()
    except ValueError:
        media_data = {}
    media_id = media_data.get("id") if isinstance(media_data, dict) else None
    if upload.status_code >= 300 or not media_id:
        error = media_data.get("error") if isinstance(media_data, dict) else {}
        code = error.get("code") if isinstance(error, dict) else None
        logger.warning("WhatsApp media upload failed (http=%s, code=%s)", upload.status_code, code)
        raise WhatsAppCloudError("WhatsApp n'a pas accepté le document PDF.")

    template_name = _env("ORIA_WHATSAPP_TICKET_TEMPLATE_NAME")
    language = _env("ORIA_WHATSAPP_TICKET_TEMPLATE_LANGUAGE", "fr")
    if template_name:
        # Template must be approved in WhatsApp Manager with a DOCUMENT header
        # and exactly three text parameters in its BODY.
        parts = [part.strip() for part in str(caption).split("|", 2)]
        while len(parts) < 3:
            parts.append("")
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": language},
                "components": [
                    {"type": "header", "parameters": [
                        {"type": "document", "document": {"id": str(media_id), "filename": filename}}
                    ]},
                    {"type": "body", "parameters": [
                        {"type": "text", "text": value[:256]} for value in parts
                    ]},
                ],
            },
        }
        delivery_mode = "approved_template"
    else:
        payload = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "document",
            "document": {"id": str(media_id), "filename": filename, "caption": str(caption or "").replace("|", " · ")[:1024]},
        }
        delivery_mode = "customer_service_window"
    data = _graph_json(f"{number_id}/messages", payload, access_token=access_token)
    messages = data.get("messages") if isinstance(data, dict) else None
    if not isinstance(messages, list) or not messages or not messages[0].get("id"):
        raise WhatsAppCloudError("WhatsApp n'a pas confirmé l'envoi du document.")
    return {"message_id": str(messages[0]["id"]), "media_id": str(media_id), "mode": delivery_mode}


def _whatsapp_session(assistant: Mapping[str, Any], phone_number_id: str, wa_id: str) -> tuple[str, str]:
    """Return a stable visitor token and conversation for this assistant + WA sender."""
    from app.core.supabase import supabase
    from app.services.oria_assistant_service import start_visitor_conversation

    secret = _env("ORIA_WHATSAPP_SESSION_SECRET")
    if not secret:
        raise HTTPException(503, "La clé de session WhatsApp ORIA n'est pas configurée.")
    normalized_phone = normalize_whatsapp_recipient(wa_id)
    session_key = f"{assistant['id']}:{phone_number_id}:{normalized_phone}".encode("utf-8")
    visitor_token = hmac.new(secret.encode("utf-8"), session_key, hashlib.sha256).hexdigest()
    token_hash = hashlib.sha256(visitor_token.encode("utf-8")).hexdigest()
    try:
        response = (
            supabase.table("oria_assistant_conversations").select("id")
            .eq("assistant_id", str(assistant["id"]))
            .eq("owner_user_id", str(assistant["owner_user_id"]))
            .eq("visitor_token_hash", token_hash).limit(1).execute()
        )
        rows = getattr(response, "data", None)
        if isinstance(rows, list) and rows and rows[0].get("id"):
            return str(rows[0]["id"]), visitor_token
    except Exception as exc:
        logger.exception("WhatsApp assistant session lookup failed")
        raise HTTPException(503, "Impossible de retrouver la conversation WhatsApp ORIA.") from exc

    try:
        created = start_visitor_conversation(assistant, visitor_token=visitor_token)
        return str(created["conversation_id"]), visitor_token
    except HTTPException:
        raise
    except Exception as exc:
        # Concurrent first messages may race to insert the same stable session.
        try:
            response = (
                supabase.table("oria_assistant_conversations").select("id")
                .eq("assistant_id", str(assistant["id"]))
                .eq("owner_user_id", str(assistant["owner_user_id"]))
                .eq("visitor_token_hash", token_hash).limit(1).execute()
            )
            rows = getattr(response, "data", None)
            if isinstance(rows, list) and rows and rows[0].get("id"):
                return str(rows[0]["id"]), visitor_token
        except Exception:
            logger.exception("WhatsApp assistant session recovery failed")
        raise HTTPException(503, "Impossible de démarrer la conversation WhatsApp ORIA.") from exc


def process_whatsapp_incoming_message(
    *,
    phone_number_id: str,
    wa_id: str,
    message_id: str,
    message_text: str,
) -> None:
    """Resolve the tenant from Meta's phone_number_id and reuse its ORIA assistant."""
    from app.services.oria_assistant_service import get_owner_assistant, send_visitor_message
    from app.services.oria_assistant_requests_service import (
        cancel_visitor_request_draft,
        confirm_visitor_request,
        visitor_pending_request,
    )
    from app.services.oria_whatsapp_connection_service import (
        get_connection_for_phone,
    )

    connection = get_connection_for_phone(str(phone_number_id))
    if not connection:
        logger.warning("Ignoring WhatsApp webhook for an unconnected phone_number_id")
        return

    owner_user_id = str(connection["owner_user_id"])
    assistant_id = str(connection["assistant_id"])
    access_token = str(connection["access_token"])
    try:
        assistant = get_owner_assistant(owner_user_id, assistant_id)
    except HTTPException:
        logger.warning("Connected WhatsApp assistant is no longer available")
        return
    if assistant.get("archived_at") is not None or not assistant.get("is_public"):
        send_whatsapp_text(
            wa_id,
            "L'assistant de cette entreprise est momentanément indisponible. Merci de contacter directement l'entreprise.",
            phone_number_id=phone_number_id,
            access_token=access_token,
        )
        return

    try:
        conversation_id, visitor_token = _whatsapp_session(assistant, phone_number_id, wa_id)
    except HTTPException as exc:
        if exc.status_code in {402, 403}:
            send_whatsapp_text(
                wa_id,
                "L'assistant IA de cette entreprise n'est pas disponible avec sa configuration actuelle. "
                "Vous pouvez contacter directement l'entreprise.",
                phone_number_id=phone_number_id,
                access_token=access_token,
            )
            return
        raise

    clean = str(message_text or "").strip()
    if not clean:
        send_whatsapp_text(
            wa_id,
            "Je peux traiter les messages écrits pour le moment. Décris-moi ce dont tu as besoin.",
            phone_number_id=phone_number_id,
            access_token=access_token,
        )
        return

    command = re.sub(r"[^a-zà-ÿ]", "", clean.casefold())
    pending = visitor_pending_request(str(assistant["id"]), conversation_id, visitor_token)
    if pending and command in {"confirmer", "confirme", "oui"}:
        result = confirm_visitor_request(
            assistant=assistant, conversation_id=conversation_id,
            visitor_token=visitor_token, draft_id=str(pending.get("draft_id") or ""),
        )
        send_whatsapp_text(
            wa_id, str(result.get("message") or "Votre demande a été transmise à l'organisateur."),
            phone_number_id=phone_number_id, access_token=access_token,
        )
        return
    if pending and command in {"annuler", "annule", "non"}:
        result = cancel_visitor_request_draft(
            assistant=assistant, conversation_id=conversation_id,
            visitor_token=visitor_token, draft_id=str(pending.get("draft_id") or ""),
        )
        send_whatsapp_text(
            wa_id, str(result.get("message") or "La demande a été annulée."),
            phone_number_id=phone_number_id, access_token=access_token,
        )
        return

    try:
        request_uuid = str(uuid.uuid5(
            uuid.NAMESPACE_URL, f"oria-whatsapp:{phone_number_id}:{message_id}"
        ))
        trusted_phone = "+" + normalize_whatsapp_recipient(wa_id)
        result = send_visitor_message(
            assistant=assistant,
            conversation_id=conversation_id,
            visitor_token=visitor_token,
            request_id=request_uuid,
            message=clean,
            trusted_visitor_phone=trusted_phone,
        )
        reply = str(result.get("message") or "").strip()
        draft = result.get("request_confirmation")
        if draft:
            reply = (
                reply
                + "\n\nPour transmettre ces informations à l'entreprise, répondez CONFIRMER. "
                "Pour les modifier ou abandonner, répondez ANNULER."
            ).strip()
        if not reply:
            reply = "Je n'ai pas pu préparer de réponse. Peux-tu reformuler ta demande ?"
        send_whatsapp_text(
            wa_id, reply, phone_number_id=phone_number_id, access_token=access_token,
        )
    except HTTPException as exc:
        send_whatsapp_text(
            wa_id,
            str(exc.detail)[:1000] if exc.status_code in {402, 403, 409, 429}
            else "Je rencontre momentanément un problème. Réessaie dans quelques instants.",
            phone_number_id=phone_number_id,
            access_token=access_token,
        )
        if exc.status_code >= 500:
            raise
    except Exception:
        logger.exception("ORIA WhatsApp assistant processing failed (wamid=%s)", message_id[:80])
        send_whatsapp_text(
            wa_id,
            "Je rencontre momentanément un problème. Réessaie dans quelques instants.",
            phone_number_id=phone_number_id,
            access_token=access_token,
        )
        raise
