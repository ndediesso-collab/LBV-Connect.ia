"""Meta WhatsApp Cloud API webhook endpoints for ORIA Assistant."""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import PlainTextResponse

from app.services.oria_whatsapp_cloud_service import (
    WhatsAppCloudError,
    process_whatsapp_incoming_message,
    verify_webhook_signature,
    whatsapp_webhook_ready,
)

logger = logging.getLogger("oria.whatsapp.webhook")
router = APIRouter(tags=["ORIA WhatsApp Cloud API"])


def _message_text(message: dict[str, Any]) -> str | None:
    kind = str(message.get("type") or "")
    if kind == "text":
        value = (message.get("text") or {}).get("body")
        return str(value).strip() if isinstance(value, str) else None
    if kind == "interactive":
        interactive = message.get("interactive") or {}
        for key in ("button_reply", "list_reply"):
            item = interactive.get(key)
            if isinstance(item, dict):
                title = item.get("title") or item.get("id")
                if isinstance(title, str) and title.strip():
                    return title.strip()
    if kind == "button":
        button = message.get("button") or {}
        text = button.get("text") or button.get("payload")
        return str(text).strip() if isinstance(text, str) else None
    return None


def _process_safely(phone_number_id: str, wa_id: str, message_id: str, text: str) -> None:
    try:
        process_whatsapp_incoming_message(
            phone_number_id=phone_number_id,
            wa_id=wa_id,
            message_id=message_id,
            message_text=text,
        )
    except Exception:
        logger.exception("WhatsApp inbound message processing failed (wamid=%s)", message_id[:80])


@router.get("/webhooks/whatsapp", response_class=PlainTextResponse)
def verify_whatsapp_webhook(request: Request):
    """Meta webhook challenge verification."""
    verify_token = str(os.getenv("ORIA_WHATSAPP_WEBHOOK_VERIFY_TOKEN") or "").strip()
    mode = request.query_params.get("hub.mode") or request.query_params.get("hub[mode]")
    supplied_token = request.query_params.get("hub.verify_token") or request.query_params.get("hub[verify_token]")
    challenge = request.query_params.get("hub.challenge") or request.query_params.get("hub[challenge]")
    if not verify_token:
        raise HTTPException(503, "Le token de vérification WhatsApp n'est pas configuré.")
    if mode != "subscribe" or supplied_token != verify_token or not challenge:
        raise HTTPException(403, "Vérification du webhook WhatsApp refusée.")
    return PlainTextResponse(challenge, status_code=200)


@router.post("/webhooks/whatsapp")
async def receive_whatsapp_webhook(request: Request, background_tasks: BackgroundTasks):
    """Validate Meta's signature, enqueue each inbound message, and acknowledge quickly."""
    app_secret = str(os.getenv("ORIA_WHATSAPP_APP_SECRET") or "").strip()
    if not app_secret:
        raise HTTPException(503, "Le secret de l'application Meta n'est pas configuré.")
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    if not verify_webhook_signature(raw_body, signature, app_secret):
        raise HTTPException(401, "Signature du webhook WhatsApp invalide.")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(400, "Charge utile WhatsApp invalide.") from exc
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return {"success": True, "ignored": True}

    accepted = 0
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            metadata = value.get("metadata") or {}
            phone_number_id = str(metadata.get("phone_number_id") or "").strip()
            if not phone_number_id:
                continue
            for item in value.get("messages") or []:
                if not isinstance(item, dict):
                    continue
                sender = str(item.get("from") or "").strip()
                message_id = str(item.get("id") or "").strip()
                message_text = _message_text(item)
                if not sender or not message_id or not message_text:
                    # Delivery/read status callbacks and unsupported media types are acknowledged.
                    continue
                background_tasks.add_task(
                    _process_safely, phone_number_id, sender, message_id, message_text,
                )
                accepted += 1
    return {"success": True, "accepted": accepted}
