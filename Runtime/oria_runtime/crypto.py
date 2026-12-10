from __future__ import annotations

import base64
import json
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


def b64u_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def b64u_decode(value: str) -> bytes:
    clean = str(value or "").strip()
    if not clean or len(clean) > 4096:
        raise ValueError("Encodage cryptographique invalide.")
    return base64.b64decode((clean + "=" * (-len(clean) % 4)).encode("ascii"), altchars=b"-_", validate=True)


def raw_public_key(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def canonical_device_token_message(device_id: str, timestamp: int, nonce: str) -> bytes:
    return f"oria-code-runtime-token-v1\n{device_id}\n{int(timestamp)}\n{nonce}".encode("utf-8")


def canonical_runtime_message(message: dict[str, Any]) -> bytes:
    body = {
        "device_id": str(message.get("device_id") or ""),
        "message_id": str(message.get("id") or message.get("message_id") or ""),
        "message_type": str(message.get("message_type") or ""),
        "payload": message.get("payload") if isinstance(message.get("payload"), dict) else {},
        "project_id": str(message.get("project_id")) if message.get("project_id") else None,
        "version": 1,
    }
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def canonical_runtime_event_message(event: dict[str, Any]) -> bytes:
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


def verify_server_message(public_key_b64: str, message: dict[str, Any]) -> None:
    public_key = Ed25519PublicKey.from_public_bytes(b64u_decode(public_key_b64))
    public_key.verify(b64u_decode(str(message.get("signature") or "")), canonical_runtime_message(message))


def sign_device_event(private_key: Ed25519PrivateKey, event: dict[str, Any]) -> str:
    return b64u_encode(private_key.sign(canonical_runtime_event_message(event)))
