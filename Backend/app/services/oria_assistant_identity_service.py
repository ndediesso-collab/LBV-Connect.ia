from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import uuid
from html import escape as html_escape
from typing import Any, Mapping

import requests

from fastapi import HTTPException

from app.services.oria_assistant_customer_service import ensure_visitor_customer, _visitor_hash
from app.core.supabase import supabase


RECOVERY_ALPHABET = "BCDFGHJKLMNPQRSTVWXYZ23456789"
RECOVERY_CODE_LENGTH = 12
RECOVERY_TTL_MINUTES = 15
RECOVERY_MAX_ATTEMPTS = 5
logger = logging.getLogger("oria.assistant.identity")


def _object(data: Any) -> dict[str, Any]:
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise RuntimeError("ORIA Assistant identity recovery RPC returned an invalid object")
    return data


def _run_rpc(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = supabase.rpc(name, payload).execute()
    return _object(getattr(response, "data", None))


def _code_hash(code: str) -> str:
    normalized = "".join(str(code or "").upper().replace("-", "").split())
    if len(normalized) != RECOVERY_CODE_LENGTH or any(char not in RECOVERY_ALPHABET for char in normalized):
        raise HTTPException(422, "Code de récupération invalide.")
    return hashlib.sha256(normalized.encode("ascii")).hexdigest()


def _new_code() -> str:
    return "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))


def create_recovery_challenge(
    assistant: Mapping[str, Any],
    conversation_id: str,
    visitor_token: str,
) -> dict[str, Any]:
    if not str(assistant.get("commerce_business_id") or "").strip():
        raise HTTPException(409, "La récupération de fiche client n'est pas disponible pour cet assistant.")

    ensure_visitor_customer(assistant, conversation_id, visitor_token)
    code = _new_code()
    try:
        result = _run_rpc("oria_commerce_assistant_identity_recovery_create_v1", {
            "p_assistant_id": str(assistant["id"]),
            "p_conversation_id": str(conversation_id),
            "p_visitor_token_sha256": _visitor_hash(visitor_token),
            "p_code_hash": hashlib.sha256(code.encode("ascii")).hexdigest(),
        })
    except Exception as exc:
        if "Too many recovery requests" in str(exc):
            raise HTTPException(429, "Trop de codes de récupération demandés. Réessayez plus tard.") from exc
        raise HTTPException(503, "Impossible de préparer la récupération de cette fiche client.") from exc

    return {
        "success": True,
        "challenge_id": result.get("challenge_id"),
        "recovery_code": "-".join(code[index:index + 4] for index in range(0, len(code), 4)),
        "expires_at": result.get("expires_at"),
        "customer_id": result.get("customer_id"),
        "display_name": result.get("display_name"),
    }


def verify_recovery_challenge(
    assistant: Mapping[str, Any],
    conversation_id: str,
    visitor_token: str,
    challenge_id: str,
    recovery_code: str,
) -> dict[str, Any]:
    normalized_code = "".join(str(recovery_code or "").upper().split())
    code_hash = _code_hash(normalized_code)
    # A new browser already has a conversation but may not yet have a CRM session.
    # Create its provisional profile before attempting the cross-device handover.
    ensure_visitor_customer(assistant, conversation_id, visitor_token)
    try:
        result = _run_rpc("oria_commerce_assistant_identity_recovery_verify_v1", {
            "p_assistant_id": str(assistant["id"]),
            "p_conversation_id": str(conversation_id),
            "p_visitor_token_sha256": _visitor_hash(visitor_token),
            "p_challenge_id": str(challenge_id),
            "p_code_hash": code_hash,
        })
    except Exception as exc:
        if "Recovery verification failed" in str(exc):
            raise HTTPException(401, "Le code de récupération est invalide ou expiré.") from exc
        raise HTTPException(503, "Impossible de vérifier ce code pour le moment.") from exc

    if result.get("success") is not True:
        raise HTTPException(401, "Le code de récupération est invalide ou expiré.")

    return {
        "success": True,
        "customer_id": result.get("customer_id"),
        "display_name": result.get("display_name"),
        "identity_recovered_at": result.get("identity_recovered_at"),
    }



EMAIL_RECOVERY_CODE_LENGTH = 8
EMAIL_RECOVERY_TTL_MINUTES = 10


def _email_recovery_code_hash(code: str) -> str:
    normalized = str(code or "").strip()
    if len(normalized) != EMAIL_RECOVERY_CODE_LENGTH or not normalized.isdigit():
        raise HTTPException(422, "Code de vérification invalide.")
    pepper = os.getenv("ORIA_ASSISTANT_RECOVERY_HMAC_KEY", "").strip()
    if len(pepper) < 32:
        raise HTTPException(503, "La récupération par e-mail n'est pas encore configurée.")
    message = f"oria-assistant-email-recovery:v1:{normalized}".encode("ascii")
    return hmac.new(pepper.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _send_email_recovery_code(email: str, code: str) -> None:
    from app.services.oria_assistant_email_worker import (
        BREVO_URL,
        _configuration,
        worker_ready,
    )

    if not worker_ready():
        raise HTTPException(503, "La récupération par e-mail n'est pas encore activée.")
    api_key, sender, sender_name = _configuration()
    safe_code = html_escape(code)
    html_content = (
        "<div style='font-family:Arial,sans-serif;max-width:520px;margin:auto;color:#171717'>"
        "<h2>Récupération de votre fiche client ORIA</h2>"
        "<p>Utilisez le code ci-dessous pour retrouver votre fiche et vos anciennes conversations.</p>"
        f"<p style='font-size:28px;font-weight:700;letter-spacing:6px;padding:18px;background:#f4f4f2;text-align:center'>{safe_code}</p>"
        "<p>Ce code expire dans 10 minutes et ne peut être utilisé qu'une seule fois.</p>"
        "<p>Ne le communiquez à personne. Si vous n'avez pas demandé cette récupération, ignorez ce message.</p>"
        "<p>ORIA Assistant</p></div>"
    )
    payload = {
        "sender": {"email": sender, "name": sender_name},
        "to": [{"email": email}],
        "subject": "Votre code de récupération ORIA",
        "htmlContent": html_content,
        "textContent": (
            "Récupération de votre fiche client ORIA\n\n"
            f"Votre code : {code}\n\n"
            "Il expire dans 10 minutes et ne peut être utilisé qu'une seule fois. "
            "Ne le communiquez à personne. Si vous n'avez pas demandé cette récupération, ignorez ce message."
        ),
    }
    reply_to = os.getenv("ORIA_ASSISTANT_EMAIL_REPLY_TO", "").strip()
    if reply_to:
        payload["replyTo"] = {"email": reply_to}

    try:
        response = requests.post(
            BREVO_URL,
            json=payload,
            headers={
                "api-key": api_key,
                "accept": "application/json",
                "content-type": "application/json",
            },
            timeout=12,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise RuntimeError("ORIA Assistant recovery email could not be delivered") from exc

    if response.status_code not in (200, 201, 202):
        # Do not put the provider response, recipient address or OTP in logs/exceptions.
        raise RuntimeError(f"ORIA Assistant recovery email delivery failed ({response.status_code})")


def start_email_recovery(
    assistant: Mapping[str, Any],
    conversation_id: str,
    visitor_token: str,
    email: str,
) -> dict[str, Any]:
    clean_email = str(email or "").strip().lower()
    if len(clean_email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", clean_email):
        raise HTTPException(422, "Saisissez une adresse e-mail valide.")
    if not str(assistant.get("commerce_business_id") or "").strip():
        raise HTTPException(409, "La récupération de fiche client n'est pas disponible pour cet assistant.")

    # The OTP HMAC pepper and dedicated Assistant Brevo account are required
    # before a challenge is created. This avoids persisting unusable challenges.
    _email_recovery_code_hash("00000000")
    from app.services.oria_assistant_email_worker import worker_ready
    if not worker_ready():
        raise HTTPException(503, "La récupération par e-mail n'est pas encore activée.")

    ensure_visitor_customer(assistant, conversation_id, visitor_token)
    code = f"{secrets.randbelow(10 ** EMAIL_RECOVERY_CODE_LENGTH):0{EMAIL_RECOVERY_CODE_LENGTH}d}"
    code_hash = _email_recovery_code_hash(code)
    visitor_hash = _visitor_hash(visitor_token)

    try:
        result = _run_rpc("oria_commerce_assistant_identity_email_recovery_prepare_v1", {
            "p_assistant_id": str(assistant["id"]),
            "p_conversation_id": str(conversation_id),
            "p_visitor_token_sha256": visitor_hash,
            "p_email": clean_email,
            "p_code_hmac_sha256": code_hash,
        })
    except Exception as exc:
        if "Too many email recovery requests" in str(exc) or "Daily recovery email limit reached" in str(exc):
            raise HTTPException(429, "Trop de demandes de récupération. Réessayez plus tard.") from exc
        logger.exception("ORIA Assistant email recovery challenge preparation failed")
        raise HTTPException(503, "Impossible de préparer la récupération par e-mail.") from exc

    challenge_id = str(result.get("challenge_id") or "")
    if challenge_id:
        target_email = str(result.get("target_email") or "")
        try:
            _send_email_recovery_code(target_email, code)
        except Exception as exc:
            try:
                _run_rpc("oria_commerce_assistant_identity_email_recovery_cancel_v1", {
                    "p_assistant_id": str(assistant["id"]),
                    "p_conversation_id": str(conversation_id),
                    "p_visitor_token_sha256": visitor_hash,
                    "p_challenge_id": challenge_id,
                })
            except Exception:
                logger.exception("ORIA Assistant recovery challenge cleanup failed")
            if isinstance(exc, HTTPException):
                raise
            logger.warning("ORIA Assistant recovery email delivery failed; challenge cancelled")
            raise HTTPException(503, "Le code n'a pas pu être envoyé. Réessayez plus tard.") from exc
    else:
        # A non-existent challenge id keeps the public response shape identical
        # whether or not the submitted address belongs to an existing customer.
        challenge_id = str(uuid.uuid4())

    return {
        "success": True,
        "challenge_id": challenge_id,
        "message": (
            "Si cette adresse correspond à une fiche client de cette boutique, "
            "un code de vérification vient d'être envoyé. Vérifiez aussi vos courriers indésirables."
        ),
    }


def verify_email_recovery(
    assistant: Mapping[str, Any],
    conversation_id: str,
    visitor_token: str,
    challenge_id: str,
    code: str,
) -> dict[str, Any]:
    code_hash = _email_recovery_code_hash(code)
    ensure_visitor_customer(assistant, conversation_id, visitor_token)
    try:
        result = _run_rpc("oria_commerce_assistant_identity_email_recovery_verify_v1", {
            "p_assistant_id": str(assistant["id"]),
            "p_conversation_id": str(conversation_id),
            "p_visitor_token_sha256": _visitor_hash(visitor_token),
            "p_challenge_id": str(challenge_id),
            "p_code_hmac_sha256": code_hash,
        })
    except Exception as exc:
        if "Email recovery verification failed" in str(exc):
            raise HTTPException(401, "Le code est invalide ou expiré. Demandez-en un nouveau.") from exc
        logger.exception("ORIA Assistant email recovery verification failed")
        raise HTTPException(503, "Impossible de vérifier ce code pour le moment.") from exc

    if result.get("success") is not True:
        raise HTTPException(401, "Le code est invalide ou expiré. Demandez-en un nouveau.")

    return {
        "success": True,
        "customer_id": result.get("customer_id"),
        "display_name": result.get("display_name"),
        "identity_recovered_at": result.get("identity_recovered_at"),
        "conversation_count": result.get("conversation_count", 0),
        "message": "Votre fiche client et vos anciennes conversations ont été retrouvées.",
    }
