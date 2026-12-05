from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, getaddresses
from typing import Any
from uuid import UUID, uuid4

import httpx

from app.core.supabase import supabase
from app.services import oria_plugins_service as credentials


MAX_ACTION_TTL_SECONDS = 600
MAX_ACTION_PAYLOAD_BYTES = 64_000
MAX_PENDING_ACTIONS = 25

# These names describe the first planned write actions. They are not tool
# registrations: providers remain read-only until scopes and handlers ship.
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
MAX_EMAIL_RECIPIENTS_PER_FIELD = 20
MAX_EMAIL_BODY_CHARS = 20_000
_EMAIL_ADDRESS = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")

ACTION_PROVIDER_ALLOWLIST = {
    "gmail.send_email": "google",
}


class PluginActionApprovalError(RuntimeError):
    """Base error for the ORIA Plugins approval lifecycle."""


class PluginActionNotAvailable(PluginActionApprovalError):
    """Action is missing, expired, cancelled, or already consumed."""


class PluginActionConfigurationError(PluginActionApprovalError):
    """The approval store or encryption vault is unavailable."""


class PluginActionExecutionError(PluginActionApprovalError):
    """The provider definitively rejected the approved action."""


class PluginActionExecutionUncertain(PluginActionApprovalError):
    """The provider may have accepted the request; it must not be retried blindly."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _action_aad(user_id: str, action_id: str) -> str:
    return f"oria-plugin-pending-action|{user_id}|{action_id}"


def _validate_action_payload(
    *,
    provider: str,
    action_name: str,
    arguments: dict[str, Any],
    preview: dict[str, Any],
    ttl_seconds: int,
) -> dict[str, Any]:
    if ACTION_PROVIDER_ALLOWLIST.get(action_name) != provider:
        raise ValueError("Type d'action ORIA Plugins non autorisé.")
    if not isinstance(arguments, dict) or not isinstance(preview, dict):
        raise ValueError("Les arguments et l'aperçu doivent être des objets.")
    if type(ttl_seconds) is not int or not 30 <= ttl_seconds <= MAX_ACTION_TTL_SECONDS:
        raise ValueError("La durée de confirmation doit être comprise entre 30 et 600 secondes.")
    if not preview:
        raise ValueError("Un aperçu visible doit être fourni avant confirmation.")
    payload = {"arguments": arguments, "preview": preview}
    try:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError("Le contenu de l'action n'est pas sérialisable.") from exc
    if len(encoded.encode("utf-8")) > MAX_ACTION_PAYLOAD_BYTES:
        raise ValueError("Le contenu de l'action dépasse la limite autorisée.")
    return payload


def _email_recipients(value: Any, field: str, *, required: bool) -> list[str]:
    if value is None or value == "":
        if required:
            raise ValueError(f"Ajoute au moins un destinataire dans le champ {field}.")
        return []
    raw_values = value if isinstance(value, list) else [value]
    if not raw_values or len(raw_values) > MAX_EMAIL_RECIPIENTS_PER_FIELD:
        raise ValueError(f"Le champ {field} accepte au maximum {MAX_EMAIL_RECIPIENTS_PER_FIELD} destinataires.")
    recipients: list[str] = []
    for raw in raw_values:
        if not isinstance(raw, str) or len(raw) > 2_000 or "\r" in raw or "\n" in raw:
            raise ValueError(f"Format de destinataire invalide dans {field}.")
        for display_name, address in getaddresses([raw]):
            address = str(address or "").strip()
            display_name = str(display_name or "").strip()
            if not address:
                continue
            if not _EMAIL_ADDRESS.fullmatch(address) or "\r" in display_name or "\n" in display_name:
                raise ValueError(f"Adresse e-mail invalide dans {field}.")
            recipients.append(formataddr((display_name, address)) if display_name else address)
    if required and not recipients:
        raise ValueError(f"Ajoute au moins un destinataire dans le champ {field}.")
    if len(recipients) > MAX_EMAIL_RECIPIENTS_PER_FIELD:
        raise ValueError(f"Le champ {field} accepte au maximum {MAX_EMAIL_RECIPIENTS_PER_FIELD} destinataires.")
    return recipients


def prepare_gmail_send_action(*, user_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Create an encrypted proposal. This function never calls Gmail."""
    if not isinstance(arguments, dict):
        raise ValueError("Contenu de l'e-mail invalide.")
    to = _email_recipients(arguments.get("to"), "À", required=True)
    cc = _email_recipients(arguments.get("cc"), "Cc", required=False)
    bcc = _email_recipients(arguments.get("bcc"), "Cci", required=False)
    subject = arguments.get("subject")
    body = arguments.get("body")
    if not isinstance(subject, str) or len(subject) > 998 or "\r" in subject or "\n" in subject:
        raise ValueError("L'objet de l'e-mail est invalide ou trop long.")
    if not isinstance(body, str) or not body.strip() or len(body) > MAX_EMAIL_BODY_CHARS:
        raise ValueError("Le contenu de l'e-mail est vide ou dépasse la limite autorisée.")
    if "\x00" in body:
        raise ValueError("Le contenu de l'e-mail contient un caractère interdit.")

    normalized = {
        "to": to,
        "cc": cc,
        "bcc": bcc,
        "subject": subject.strip(),
        "body": body,
    }
    preview = {
        "title": "Envoyer un e-mail via Gmail",
        "to": ", ".join(to),
        "cc": ", ".join(cc),
        "bcc": ", ".join(bcc),
        "subject": subject.strip(),
        "body": body,
    }
    return create_pending_action(
        user_id=user_id,
        provider="google",
        action_name="gmail.send_email",
        arguments=normalized,
        preview=preview,
        ttl_seconds=300,
    )


def _send_action_audit_start(user_id: str) -> str:
    audit_id = str(uuid4())
    try:
        supabase.table("oria_plugin_action_logs").insert({
            "id": audit_id,
            "user_id": str(user_id),
            "provider": "google",
            "tool_name": "gmail_send_email",
            "status": "started",
        }).execute()
    except Exception as exc:
        raise PluginActionConfigurationError(
            "La journalisation ORIA Plugins est indisponible ; envoi annulé."
        ) from exc
    return audit_id


def _send_action_audit_finish(audit_id: str, *, status: str, error_code: str | None = None) -> None:
    try:
        supabase.table("oria_plugin_action_logs").update({
            "status": status,
            "resource_count": 1 if status == "success" else 0,
            "error_code": error_code,
        }).eq("id", audit_id).execute()
    except Exception:
        # The action lifecycle row still records executing/uncertain/failure.
        pass


def execute_claimed_action(*, action: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Execute one atomically claimed action. Uncertain outcomes are never retried."""
    if action.get("action_name") != "gmail.send_email" or action.get("status") != "executing":
        raise PluginActionNotAvailable("Cette action ne peut pas être exécutée.")
    arguments = action.get("_arguments")
    if not isinstance(arguments, dict):
        raise PluginActionConfigurationError("Contenu chiffré de l'action invalide.")

    action_id = str(action.get("id") or "")
    finalized = False
    audit_id: str | None = None

    def finish(*, succeeded: bool, uncertain: bool = False, summary: dict[str, Any] | None = None) -> None:
        nonlocal finalized
        finish_claimed_action(
            action_id=action_id,
            user_id=user_id,
            succeeded=succeeded,
            uncertain=uncertain,
            result_summary=summary or {},
        )
        finalized = True

    try:
        connection = credentials._connection_row(str(user_id), "google")
        if not connection or connection.get("status") != "connected":
            raise PluginActionExecutionError("La connexion Gmail doit être renouvelée.")
        scopes = set(str(item) for item in (connection.get("scopes") or []))
        if GMAIL_SEND_SCOPE not in scopes:
            raise PluginActionExecutionError(
                "L'envoi Gmail n'est pas autorisé. Active cette permission dans Paramètres > Plugins."
            )
        saved_credentials = credentials._decode_connection(connection)
        saved_credentials = credentials._refresh_if_needed(connection, saved_credentials)
        token = str(saved_credentials.get("access_token") or "")
        if not token:
            raise PluginActionExecutionError("La connexion Gmail doit être renouvelée.")

        message = EmailMessage()
        message["To"] = ", ".join(arguments.get("to") or [])
        if arguments.get("cc"):
            message["Cc"] = ", ".join(arguments["cc"])
        if arguments.get("bcc"):
            message["Bcc"] = ", ".join(arguments["bcc"])
        message["Subject"] = str(arguments.get("subject") or "")
        message.set_content(str(arguments.get("body") or ""))
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")

        # Audit must be durable before the external side effect starts.
        audit_id = _send_action_audit_start(str(user_id))
        try:
            with httpx.Client(timeout=20.0, follow_redirects=False) as client:
                response = client.post(
                    GMAIL_SEND_URL,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                    json={"raw": raw},
                )
        except httpx.RequestError as exc:
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": "provider_outcome_uncertain"})
            except Exception:
                # Keep the action un-replayable in executing if the state store is down.
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
            raise PluginActionExecutionUncertain(
                "Gmail n'a pas confirmé le résultat de l'envoi. Vérifie ta boîte d'envoi avant de recommencer."
            ) from exc

        if response.status_code >= 500 or response.status_code == 429:
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": f"provider_http_{response.status_code}"})
            except Exception:
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
            raise PluginActionExecutionUncertain(
                "Gmail n'a pas confirmé le résultat de l'envoi. Vérifie ta boîte d'envoi avant de recommencer."
            )

        if response.status_code == 401:
            credentials.mark_connection_status(
                user_id=str(user_id), provider="google", status="reauth_required"
            )
            raise PluginActionExecutionError("La connexion Gmail a expiré. Reconnecte Gmail.")
        if response.status_code >= 400:
            raise PluginActionExecutionError(
                "Gmail a refusé l'envoi. Vérifie les destinataires et les autorisations, puis prépare un nouvel e-mail."
            )

        try:
            provider_result = response.json()
        except ValueError as exc:
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": "provider_response_unreadable"})
            except Exception:
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
            raise PluginActionExecutionUncertain(
                "Gmail a répondu sans résultat vérifiable. Vérifie ta boîte d'envoi avant de recommencer."
            ) from exc
        if not isinstance(provider_result, dict) or not provider_result.get("id"):
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": "provider_message_id_missing"})
            except Exception:
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
            raise PluginActionExecutionUncertain(
                "Gmail n'a pas fourni de confirmation exploitable. Vérifie ta boîte d'envoi avant de recommencer."
            )

        summary = {
            "provider_message_id": str(provider_result["id"])[:200],
            "provider_thread_id": str(provider_result.get("threadId") or "")[:200],
        }
        try:
            finish(succeeded=True, summary=summary)
        except Exception as exc:
            # Gmail already accepted the message. Never turn a failed local
            # finalization into a retryable action or mark it as a clear failure.
            try:
                finish(
                    succeeded=False,
                    uncertain=True,
                    summary={
                        "provider_message_id": str(provider_result["id"])[:200],
                        "error_code": "local_finalization_failed",
                    },
                )
            except Exception:
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="local_finalization_failed")
            raise PluginActionExecutionUncertain(
                "Gmail a accepté l'e-mail, mais ORIA n'a pas pu enregistrer le résultat. Vérifie ta boîte d'envoi ; ne renvoie pas ce message."
            ) from exc
        _send_action_audit_finish(audit_id, status="success")
        return summary

    except PluginActionExecutionUncertain:
        raise
    except Exception as exc:
        if not finalized:
            try:
                finish(
                    succeeded=False,
                    summary={"error_code": type(exc).__name__[:80]},
                )
            except Exception:
                # If finalization fails, the row remains executing and cannot
                # be claimed a second time. Operators must reconcile it manually.
                pass
        if audit_id:
            _send_action_audit_finish(
                audit_id, status="error", error_code=type(exc).__name__[:80]
            )
        if isinstance(exc, PluginActionApprovalError):
            raise
        raise PluginActionExecutionError(
            "L'envoi Gmail n'a pas pu être exécuté."
        ) from exc


def _rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        return [data]
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return []
    if isinstance(data, list):
        result = []
        for item in data:
            if isinstance(item, str):
                try:
                    item = json.loads(item)
                except ValueError:
                    continue
            if isinstance(item, dict):
                result.append(item)
        return result
    return []


def _decode_action(row: dict[str, Any], *, user_id: str) -> dict[str, Any]:
    saved_user_id = str(row.get("user_id") or "")
    action_id = str(row.get("id") or "")
    if not action_id or saved_user_id != str(user_id):
        raise PluginActionNotAvailable("Action ORIA Plugins introuvable ou inaccessible.")
    saved_provider = str(row.get("provider") or "")
    saved_action_name = str(row.get("action_name") or "")
    if ACTION_PROVIDER_ALLOWLIST.get(saved_action_name) != saved_provider:
        raise PluginActionNotAvailable("Le fournisseur et le type d'action ne correspondent pas.")
    try:
        payload = credentials._decrypt_json(
            str(row.get("payload_ciphertext") or ""),
            aad=_action_aad(saved_user_id, action_id),
        )
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible de déchiffrer l'action en attente."
        ) from exc
    if not isinstance(payload, dict):
        raise PluginActionConfigurationError("Contenu de confirmation invalide.")
    preview = payload.get("preview")
    arguments = payload.get("arguments")
    if not isinstance(preview, dict) or not isinstance(arguments, dict):
        raise PluginActionConfigurationError("Contenu de confirmation incomplet.")
    return {
        "id": action_id,
        "provider": saved_provider,
        "action_name": saved_action_name,
        "status": str(row.get("status") or ""),
        "created_at": row.get("created_at"),
        "expires_at": row.get("expires_at"),
        "approved_at": row.get("approved_at"),
        "preview": preview,
        # Internal only. Routes must never serialize arguments to the browser.
        "_arguments": arguments,
    }


def create_pending_action(
    *,
    user_id: str,
    provider: str,
    action_name: str,
    arguments: dict[str, Any],
    preview: dict[str, Any],
    ttl_seconds: int = 300,
) -> dict[str, Any]:
    """Persist an encrypted action proposal; it never executes the provider action."""
    uid = str(user_id).strip()
    if not uid:
        raise ValueError("Utilisateur ORIA obligatoire.")
    payload = _validate_action_payload(
        provider=provider,
        action_name=action_name,
        arguments=arguments,
        preview=preview,
        ttl_seconds=ttl_seconds,
    )
    action_id = str(uuid4())
    expires_at = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
    try:
        ciphertext = credentials._encrypt_json(
            payload, aad=_action_aad(uid, action_id)
        )
        (
            supabase.table("oria_plugin_pending_actions")
            .insert({
                "id": action_id,
                "user_id": uid,
                "provider": provider,
                "action_name": action_name,
                "payload_ciphertext": ciphertext,
                "status": "pending",
                "expires_at": expires_at,
            })
            .execute()
        )
    except Exception as exc:
        if isinstance(exc, (ValueError, PluginActionApprovalError)):
            raise
        raise PluginActionConfigurationError(
            "Impossible d'enregistrer la confirmation ORIA Plugins."
        ) from exc
    return {
        "id": action_id,
        "provider": provider,
        "action_name": action_name,
        "status": "pending",
        "created_at": _now().isoformat(),
        "expires_at": expires_at,
        "preview": preview,
    }


def list_pending_actions(*, user_id: str) -> list[dict[str, Any]]:
    uid = str(user_id).strip()
    try:
        response = (
            supabase.table("oria_plugin_pending_actions")
            .select(
                "id,user_id,provider,action_name,payload_ciphertext,status,"
                "created_at,expires_at,approved_at"
            )
            .eq("user_id", uid)
            .in_("status", ["pending", "approved", "executing", "uncertain"])
            .order("created_at", desc=True)
            .limit(MAX_PENDING_ACTIONS)
            .execute()
        )
        rows = _rows(response.data)
        now = _now()
        visible = []
        for row in rows:
            status = str(row.get("status") or "")
            if status in {"pending", "approved"}:
                try:
                    expiry = datetime.fromisoformat(str(row.get("expires_at") or "").replace("Z", "+00:00"))
                except ValueError:
                    continue
                if expiry <= now:
                    continue
            decoded = _decode_action(row, user_id=uid)
            visible.append({key: value for key, value in decoded.items() if key != "_arguments"})
        return visible
    except PluginActionApprovalError:
        raise
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible de récupérer les confirmations ORIA Plugins."
        ) from exc


def _consume_rpc(function_name: str, *, action_id: str, user_id: str) -> dict[str, Any]:
    try:
        UUID(str(action_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Identifiant de confirmation invalide.") from exc
    try:
        response = supabase.rpc(function_name, {
            "p_action_id": str(action_id),
            "p_user_id": str(user_id),
        }).execute()
        rows = _rows(response.data)
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible de valider la confirmation ORIA Plugins."
        ) from exc
    if not rows:
        raise PluginActionNotAvailable(
            "Cette action a expiré, a déjà été utilisée ou n'est plus disponible."
        )
    return rows[0]


def confirm_and_claim_pending_action(*, action_id: str, user_id: str) -> dict[str, Any]:
    """Atomically records consent and claims the action for a single execution."""
    row = _consume_rpc(
        "oria_plugin_confirm_and_claim_action",
        action_id=action_id,
        user_id=str(user_id),
    )
    return _decode_action(row, user_id=str(user_id))


def confirm_pending_action(*, action_id: str, user_id: str) -> dict[str, Any]:
    """Atomic pending -> approved transition, bound to the authenticated owner."""
    row = _consume_rpc(
        "oria_plugin_approve_pending_action",
        action_id=action_id,
        user_id=str(user_id),
    )
    return _decode_action(row, user_id=str(user_id))


def claim_approved_action(*, action_id: str, user_id: str) -> dict[str, Any]:
    """Atomic approved -> executing claim. A second worker cannot claim it again."""
    row = _consume_rpc(
        "oria_plugin_claim_pending_action",
        action_id=action_id,
        user_id=str(user_id),
    )
    return _decode_action(row, user_id=str(user_id))


def finish_claimed_action(
    *,
    action_id: str,
    user_id: str,
    succeeded: bool,
    uncertain: bool = False,
    result_summary: dict[str, Any] | None = None,
) -> None:
    """Close a claimed action without persisting provider response bodies."""
    if type(succeeded) is not bool or type(uncertain) is not bool or (succeeded and uncertain):
        raise ValueError("État final invalide.")
    summary = result_summary or {}
    if not isinstance(summary, dict):
        raise ValueError("Le résumé du résultat doit être un objet.")
    try:
        encoded = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Résumé du résultat invalide.") from exc
    if len(encoded.encode("utf-8")) > 2_000:
        raise ValueError("Résumé du résultat trop volumineux.")
    try:
        response = (
            supabase.table("oria_plugin_pending_actions")
            .update({
                "status": "uncertain" if uncertain else ("succeeded" if succeeded else "failed"),
                "result_summary": summary,
                "completed_at": _now().isoformat(),
            })
            .eq("id", str(action_id))
            .eq("user_id", str(user_id))
            .eq("status", "executing")
            .select("id")
            .execute()
        )
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible de clôturer l'action ORIA Plugins."
        ) from exc
    if not _rows(response.data):
        raise PluginActionNotAvailable("Action non réclamée ou déjà clôturée.")


def cancel_pending_action(*, action_id: str, user_id: str) -> None:
    try:
        UUID(str(action_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Identifiant de confirmation invalide.") from exc
    try:
        response = (
            supabase.table("oria_plugin_pending_actions")
            .update({"status": "cancelled", "completed_at": _now().isoformat()})
            .eq("id", str(action_id))
            .eq("user_id", str(user_id))
            .in_("status", ["pending", "approved"])
            .select("id")
            .execute()
        )
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible d'annuler l'action ORIA Plugins."
        ) from exc
    if not _rows(response.data):
        raise PluginActionNotAvailable("Cette action n'est plus annulable.")
