from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from app.core.supabase import supabase
from app.services import oria_plugins_service as credentials


MAX_ACTION_TTL_SECONDS = 600
MAX_ACTION_PAYLOAD_BYTES = 64_000
MAX_PENDING_ACTIONS = 25

# These names describe the first planned write actions. They are not tool
# registrations: providers remain read-only until scopes and handlers ship.
ACTION_PROVIDER_ALLOWLIST = {
    "gmail.send_email": "google",
    "github.create_issue": "github",
    "supabase.write_query": "supabase",
    "render.deploy": "render",
}


class PluginActionApprovalError(RuntimeError):
    """Base error for the ORIA Plugins approval lifecycle."""


class PluginActionNotAvailable(PluginActionApprovalError):
    """Action is missing, expired, cancelled, or already consumed."""


class PluginActionConfigurationError(PluginActionApprovalError):
    """The approval store or encryption vault is unavailable."""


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
        "provider": str(row.get("provider") or ""),
        "action_name": str(row.get("action_name") or ""),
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
            .in_("status", ["pending", "approved"])
            .gt("expires_at", _now().isoformat())
            .order("created_at", desc=True)
            .limit(MAX_PENDING_ACTIONS)
            .execute()
        )
        rows = _rows(response.data)
        return [
            {key: value for key, value in _decode_action(row, user_id=uid).items()
             if key != "_arguments"}
            for row in rows
        ]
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
    result_summary: dict[str, Any] | None = None,
) -> None:
    """Close a claimed action without persisting provider response bodies."""
    if type(succeeded) is not bool:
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
                "status": "succeeded" if succeeded else "failed",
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
