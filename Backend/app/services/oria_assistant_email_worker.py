from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger("oria.assistant.email")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"
LOCAL_TZ = ZoneInfo("Africa/Libreville")
BREVO_DAILY_ACCOUNT_LIMIT = 300
RECOVERY_EMAIL_DAILY_RESERVATION = 25


def _effective_daily_limit() -> int:
    """Reserve the OTP allocation from the shared 300-message Assistant Brevo quota."""
    try:
        configured = int(os.getenv("ORIA_ASSISTANT_EMAIL_DAILY_LIMIT", str(BREVO_DAILY_ACCOUNT_LIMIT)))
    except ValueError:
        configured = BREVO_DAILY_ACCOUNT_LIMIT
    return max(1, min(configured, BREVO_DAILY_ACCOUNT_LIMIT - RECOVERY_EMAIL_DAILY_RESERVATION))


def worker_ready() -> bool:
    """Only the dedicated ORIA Assistant Brevo credentials can enable this worker."""
    return bool(
        os.getenv("ORIA_ASSISTANT_EMAIL_WORKER_ENABLED", "0").strip() == "1"
        and os.getenv("ORIA_ASSISTANT_BREVO_API_KEY", "").strip()
        and os.getenv("ORIA_ASSISTANT_EMAIL_FROM", "").strip()
    )


def _configuration() -> tuple[str, str, str]:
    # Never borrow ORIA Collaboratif credentials: Brevo is dedicated to Assistant.
    key = os.getenv("ORIA_ASSISTANT_BREVO_API_KEY", "").strip()
    sender = os.getenv("ORIA_ASSISTANT_EMAIL_FROM", "").strip()
    name = os.getenv("ORIA_ASSISTANT_EMAIL_SENDER_NAME", "ORIA Assistant").strip() or "ORIA Assistant"
    if not key or not sender or "@" not in sender:
        raise RuntimeError("oria_assistant_email_configuration_missing")
    return key, sender, name[:80]


def _build_brevo_payload(item: dict[str, Any], sender: str, sender_name: str) -> dict[str, Any]:
    """Construit le message Brevo et applique l'adresse Reply-To dédiée à Assistant."""
    payload: dict[str, Any] = {
        "sender": {"email": sender, "name": sender_name},
        "to": [{"email": str(item.get("to_email") or "")}],
        "subject": str(item.get("subject") or "Notification ORIA"),
        "htmlContent": str(item.get("html_content") or ""),
        "textContent": str(item.get("text_content") or ""),
    }
    reply_to = (os.getenv("ORIA_ASSISTANT_EMAIL_REPLY_TO") or "").strip()
    if reply_to:
        if len(reply_to) > 254 or "@" not in reply_to or any(ch.isspace() for ch in reply_to):
            raise RuntimeError("oria_assistant_email_reply_to_invalid")
        payload["replyTo"] = {"email": reply_to}
    return payload


def send_transactional_email(item: dict[str, Any]) -> str | None:
    """Envoie un e-mail immédiat via le transport et la configuration Brevo existants."""
    if not worker_ready():
        raise RuntimeError("oria_assistant_email_worker_disabled")
    key, sender, sender_name = _configuration()
    to_email = str(item.get("to_email") or "").strip()
    if not to_email or len(to_email) > 254 or "@" not in to_email or any(ch.isspace() for ch in to_email):
        raise ValueError("oria_assistant_email_recipient_invalid")

    try:
        response = requests.post(
            BREVO_URL,
            json=_build_brevo_payload(item, sender, sender_name),
            headers={
                "api-key": key,
                "accept": "application/json",
                "content-type": "application/json",
            },
            timeout=12,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise RuntimeError("oria_assistant_email_delivery_unavailable") from exc

    if response.status_code not in (200, 201, 202):
        raise RuntimeError(f"oria_assistant_email_delivery_failed_{response.status_code}")
    body = response.json() if response.content else {}
    message_id = str(body.get("messageId") or "").strip()
    return message_id[:200] or None


def _rpc(db: Any, name: str, args: dict[str, Any]) -> Any:
    response = db.rpc(name, args).execute()
    return getattr(response, "data", None)


def _next_local_midnight() -> str:
    now = datetime.now(LOCAL_TZ)
    tomorrow = (now + timedelta(days=1)).date()
    reset = datetime.combine(tomorrow, datetime.min.time(), tzinfo=LOCAL_TZ)
    return reset.astimezone(timezone.utc).isoformat()


def _retry_after(attempt_count: int) -> str:
    seconds = min(6 * 60 * 60, 60 * (2 ** min(max(attempt_count - 1, 0), 8)))
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def dispatch_batch(db: Any, batch_size: int = 10) -> dict[str, int]:
    if not worker_ready():
        return {"claimed": 0, "sent": 0, "retry": 0, "failed": 0, "disabled": 1}
    key, sender, sender_name = _configuration()
    daily_limit = _effective_daily_limit()

    claimed = _rpc(db, "oria_assistant_email_claim_v1", {
        "p_limit": max(1, min(int(batch_size), 30)),
        "p_daily_limit": daily_limit,
    })
    if not isinstance(claimed, list):
        claimed = []
    result = {"claimed": len(claimed), "sent": 0, "retry": 0, "failed": 0}

    for item in claimed:
        if not isinstance(item, dict):
            continue
        email_id = str(item.get("id") or "")
        lease_token = str(item.get("lease_token") or "")
        outcome = "retry"
        error_code = "email_delivery_unknown"
        provider_message_id = None
        retry_at = _retry_after(int(item.get("attempt_count") or 1))
        try:
            response = requests.post(
                BREVO_URL,
                json=_build_brevo_payload(item, sender, sender_name),
                headers={
                    "api-key": key,
                    "accept": "application/json",
                    "content-type": "application/json",
                },
                timeout=15,
                allow_redirects=False,
            )
            if response.status_code in (200, 201, 202):
                body = response.json() if response.content else {}
                provider_message_id = str(body.get("messageId") or "")[:200] or None
                outcome, error_code = "sent", ""
            else:
                snippet = (response.text or "")[:600].lower()
                daily_quota_error = (
                    response.status_code in (400, 403)
                    and any(term in snippet for term in (
                        "daily quota", "daily limit", "quota reached", "daily sending limit",
                        "daily email limit", "reached your daily", "maximum daily emails",
                    ))
                )
                if daily_quota_error:
                    # Actual plan quota: preserve FIFO and resume after the daily reset.
                    outcome, error_code, retry_at = "retry", "brevo_daily_quota", _next_local_midnight()
                elif response.status_code == 429:
                    # Brevo also uses 429 for API rate limiting. Do not block these
                    # transient throttling responses until the next calendar day.
                    retry_header = (response.headers.get("Retry-After") or "").strip()
                    try:
                        retry_seconds = max(1, min(int(float(retry_header)), 3600)) if retry_header else 0
                    except (TypeError, ValueError):
                        retry_seconds = 0
                    if not retry_seconds:
                        retry_seconds = min(3600, 30 * (2 ** min(max(int(item.get("attempt_count") or 1) - 1, 0), 7)))
                    retry_at = (datetime.now(timezone.utc) + timedelta(seconds=retry_seconds)).isoformat()
                    outcome, error_code = "retry", "brevo_api_rate_limit"
                elif 400 <= response.status_code < 500:
                    outcome, error_code = "failed", f"brevo_http_{response.status_code}"
                else:
                    outcome, error_code = "retry", f"brevo_http_{response.status_code}"
        except requests.RequestException as exc:
            # Ne jamais loguer le corps d'e-mail ni l'adresse destinataire.
            outcome, error_code = "retry", type(exc).__name__[:80]
        except Exception as exc:
            outcome, error_code = "retry", type(exc).__name__[:80]
            logger.exception("ORIA Assistant email provider call failed; email_id=%s", email_id)

        try:
            final = _rpc(db, "oria_assistant_email_finish_v1", {
                "p_email_id": email_id,
                "p_lease_token": lease_token,
                "p_outcome": outcome,
                "p_error": error_code or None,
                "p_provider_message_id": provider_message_id,
                "p_retry_after": retry_at if outcome == "retry" else None,
            })
            if isinstance(final, list) and final:
                final = final[0]
            if not isinstance(final, dict) or final.get("success") is not True:
                logger.warning("ORIA Assistant email finalization not confirmed; email_id=%s", email_id)
            else:
                result[outcome] += 1
        except Exception:
            # Le bail est libéré par la prochaine récupération des envois bloqués.
            logger.exception("ORIA Assistant email queue finalization failed; email_id=%s", email_id)

    return result
