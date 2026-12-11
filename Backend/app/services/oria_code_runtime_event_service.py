"""Verify and store signed events emitted by an enrolled Runtime device."""
from __future__ import annotations

import base64
import json
from typing import Any
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import HTTPException

from app.repositories.oria_code_runtime_event_repository import (
    OriaCodeRuntimeEventRepository,
    OriaCodeRuntimeEventRepositoryError,
)

_ALLOWED_EVENT_TYPES = {"started", "progress", "completed", "failed", "heartbeat", "action_required", "cancelled"}


def _decode(value: str) -> bytes:
    clean = str(value or "").strip()
    if not clean or len(clean) > 512:
        raise ValueError("signature invalide")
    padded = clean + "=" * (-len(clean) % 4)
    return base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)


def canonical_runtime_event(event: dict[str, Any]) -> bytes:
    body = {
        "device_id": str(event.get("device_id") or ""),
        "event_id": str(event.get("event_id") or ""),
        "event_type": str(event.get("event_type") or ""),
        "payload": event.get("payload") if isinstance(event.get("payload"), dict) else {},
        "project_id": str(event.get("project_id")) if event.get("project_id") else None,
        "task_id": str(event.get("task_id")) if event.get("task_id") else None,
        "version": 1,
    }
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


class OriaCodeRuntimeEventService:
    def __init__(self, repository: Any | None = None):
        self.repository = repository or OriaCodeRuntimeEventRepository()

    def accept_event(self, device: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        try:
            event_id = str(UUID(str(payload.get("event_id") or "")))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, "Identifiant d'événement Runtime invalide.") from exc
        device_id = str(device.get("id") or "")
        user_id = str(device.get("user_id") or "")
        if str(payload.get("device_id") or "") != device_id:
            raise HTTPException(403, "L'événement ne correspond pas à cet appareil.")
        event_type = str(payload.get("event_type") or "")
        if event_type not in _ALLOWED_EVENT_TYPES:
            raise HTTPException(422, "Type d'événement Runtime non autorisé.")
        event_payload = payload.get("payload")
        if not isinstance(event_payload, dict) or len(json.dumps(event_payload, ensure_ascii=False).encode("utf-8")) > 64 * 1024:
            raise HTTPException(413, "Le contenu de l'événement Runtime est invalide ou trop volumineux.")
        normalized = {
            "event_id": event_id,
            "device_id": device_id,
            "user_id": user_id,
            "project_id": payload.get("project_id"),
            "task_id": payload.get("task_id"),
            "event_type": event_type,
            "payload": event_payload,
            "signature": str(payload.get("signature") or ""),
        }
        try:
            public_key_raw = _decode(str(device.get("public_key") or ""))
            signature = _decode(normalized["signature"])
            Ed25519PublicKey.from_public_bytes(public_key_raw).verify(signature, canonical_runtime_event(normalized))
        except (ValueError, TypeError, InvalidSignature) as exc:
            raise HTTPException(401, "La signature de l'événement Runtime est invalide.") from exc
        try:
            row, created = self.repository.create_event(normalized)
            updater = getattr(self.repository, "update_task_from_event", None)
            if normalized.get("task_id") and callable(updater):
                # Idempotent status projection: retries can repair a previous
                # projection failure even when the event row already exists.
                updater(normalized)
            plan_updater = getattr(self.repository, "update_agent_plan_from_event", None)
            if normalized.get("task_id") and callable(plan_updater):
                plan_updater(normalized)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OriaCodeRuntimeEventRepositoryError as exc:
            raise HTTPException(503, "Le journal Runtime est temporairement indisponible.") from exc
        return {"event_id": row.get("event_id", event_id), "accepted": True, "duplicate": not created}
