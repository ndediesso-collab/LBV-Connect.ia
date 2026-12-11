"""Device enrollment, short-lived authentication and durable Runtime messaging."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

import jwt
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from fastapi import HTTPException

from app.repositories.oria_code_runtime_repository import (
    OriaCodeRuntimeRepository,
    OriaCodeRuntimeRepositoryError,
)

_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_DEVICE_NAME_RE = re.compile(r"^[^\x00-\x1f]{1,80}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9._+-]{1,40}$")
_MESSAGE_TYPES = {"task", "cancel", "runtime_config", "shutdown", "ping"}


def _b64url_decode(value: str) -> bytes:
    clean = str(value or "").strip()
    if not clean or len(clean) > 512:
        raise ValueError("base64 invalide")
    padded = clean + "=" * (-len(clean) % 4)
    return base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def canonical_device_token_message(device_id: str, timestamp: int, nonce: str) -> bytes:
    return f"oria-code-runtime-token-v1\n{device_id}\n{int(timestamp)}\n{nonce}".encode("utf-8")


def canonical_runtime_message(
    message_id: str,
    device_id: str,
    project_id: str | None,
    message_type: str,
    payload: dict[str, Any],
) -> bytes:
    body = {
        "device_id": device_id,
        "message_id": message_id,
        "message_type": message_type,
        "payload": payload,
        "project_id": project_id,
        "version": 1,
    }
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


class OriaCodeRuntimeService:
    ENROLLMENT_TTL_SECONDS = 15 * 60
    ACCESS_TOKEN_TTL_SECONDS = 5 * 60
    CLOCK_SKEW_SECONDS = 5 * 60

    def __init__(
        self,
        repository: Any | None = None,
        *,
        jwt_secret: str | None = None,
        message_signing_key: str | None = None,
        clock=None,
    ) -> None:
        self.repository = repository or OriaCodeRuntimeRepository()
        self.jwt_secret = jwt_secret if jwt_secret is not None else os.getenv("ORIA_CODE_RUNTIME_JWT_SECRET", "")
        self.message_signing_key = (
            message_signing_key if message_signing_key is not None
            else os.getenv("ORIA_CODE_RUNTIME_MESSAGE_SIGNING_KEY", "")
        )
        self.clock = clock or time.time

    @staticmethod
    def _uuid(value: str, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, f"Identifiant {label} invalide.") from exc

    @staticmethod
    def _repo(call, *args, **kwargs):
        try:
            return call(*args, **kwargs)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OriaCodeRuntimeRepositoryError as exc:
            raise HTTPException(503, "Le registre Runtime est temporairement indisponible.") from exc

    def create_enrollment(self, user_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        expires = datetime.fromtimestamp(self.clock() + self.ENROLLMENT_TTL_SECONDS, timezone.utc)
        row = self._repo(
            self.repository.create_enrollment,
            owner,
            token_hash,
            expires.isoformat(),
        )
        return {
            "enrollment_token": raw_token,
            "expires_at": expires.isoformat(),
            "expires_in": self.ENROLLMENT_TTL_SECONDS,
            "enrollment_id": row.get("id"),
        }

    def redeem_enrollment(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_token = str(payload.get("enrollment_token") or "").strip()
        if not 32 <= len(raw_token) <= 128:
            raise HTTPException(422, "Code d'activation invalide ou expiré.")
        name = str(payload.get("device_name") or "").strip()
        platform = str(payload.get("platform") or "").strip().lower()
        version = str(payload.get("runtime_version") or "").strip()
        if not _DEVICE_NAME_RE.fullmatch(name):
            raise HTTPException(422, "Le nom de l'appareil est invalide.")
        if platform != "windows":
            raise HTTPException(422, "Cette version du Runtime prend uniquement en charge Windows.")
        if not _VERSION_RE.fullmatch(version):
            raise HTTPException(422, "La version du Runtime est invalide.")
        try:
            raw_public_key = _b64url_decode(str(payload.get("public_key") or ""))
            if len(raw_public_key) != 32:
                raise ValueError("clé incorrecte")
            Ed25519PublicKey.from_public_bytes(raw_public_key)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, "La clé publique de l'appareil est invalide.") from exc
        public_key = _b64url_encode(raw_public_key)
        fingerprint = hashlib.sha256(raw_public_key).hexdigest()
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        device = self._repo(
            self.repository.redeem_enrollment,
            token_hash=token_hash,
            device_name=name,
            platform=platform,
            runtime_version=version,
            public_key=public_key,
            key_fingerprint=fingerprint,
        )
        if not device:
            raise HTTPException(410, "Ce code d'activation a expiré ou a déjà été utilisé.")
        return self._public_device(device)

    @staticmethod
    def _public_device(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row.get("id"),
            "device_name": row.get("device_name"),
            "platform": row.get("platform"),
            "runtime_version": row.get("runtime_version"),
            "status": row.get("status"),
            "created_at": row.get("created_at"),
            "last_seen_at": row.get("last_seen_at"),
            "revoked_at": row.get("revoked_at"),
        }

    def get_device_for_task(
        self, user_id: str, project_id: str, task_id: str
    ) -> str | None:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        task = self._uuid(task_id, "tâche")
        return self._repo(
            self.repository.get_device_for_task, owner, project, task
        )

    def list_devices(self, user_id: str) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "utilisateur")
        rows = self._repo(self.repository.list_devices, owner)
        return [self._public_device(row) for row in rows]

    def revoke_device(self, user_id: str, device_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        device = self._uuid(device_id, "appareil")
        row = self._repo(self.repository.revoke_device, owner, device)
        if row is None:
            raise HTTPException(404, "Appareil introuvable pour ce compte.")
        return {"id": row.get("id"), "status": row.get("status"), "revoked_at": row.get("revoked_at")}

    def _load_device_signing_key(self) -> Ed25519PrivateKey:
        try:
            raw = _b64url_decode(self.message_signing_key)
            if len(raw) != 32:
                raise ValueError("seed length")
            return Ed25519PrivateKey.from_private_bytes(raw)
        except (ValueError, TypeError) as exc:
            raise HTTPException(503, "La signature des messages Runtime n'est pas configurée côté serveur.") from exc

    def issue_access_token(self, payload: dict[str, Any]) -> dict[str, Any]:
        device_id = self._uuid(str(payload.get("device_id") or ""), "appareil")
        timestamp = payload.get("timestamp")
        if isinstance(timestamp, bool) or not isinstance(timestamp, int):
            raise HTTPException(422, "L'horodatage de l'appareil est invalide.")
        now = int(self.clock())
        if abs(now - timestamp) > self.CLOCK_SKEW_SECONDS:
            raise HTTPException(401, "La demande d'authentification de l'appareil a expiré.")
        nonce = str(payload.get("nonce") or "")
        if not _NONCE_RE.fullmatch(nonce):
            raise HTTPException(422, "Le nonce de l'appareil est invalide.")
        device = self._repo(self.repository.get_device, device_id)
        if not device or device.get("status") != "active":
            raise HTTPException(401, "Cet appareil n'est pas autorisé.")
        try:
            signature = _b64url_decode(str(payload.get("signature") or ""))
            public_key = Ed25519PublicKey.from_public_bytes(_b64url_decode(device.get("public_key", "")))
            public_key.verify(signature, canonical_device_token_message(device_id, timestamp, nonce))
        except (ValueError, TypeError, InvalidSignature) as exc:
            raise HTTPException(401, "La preuve cryptographique de l'appareil est invalide.") from exc
        # Validate server signing configuration before consuming the one-time nonce.
        # A temporary deployment misconfiguration must not force the device to
        # discard an otherwise valid authentication challenge.
        if len(self.jwt_secret) < 32:
            raise HTTPException(503, "L'authentification du Runtime n'est pas configurée côté serveur.")
        signer = self._load_device_signing_key()
        public_server_key = signer.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        nonce_expires = datetime.fromtimestamp(now + self.CLOCK_SKEW_SECONDS * 2, timezone.utc).isoformat()
        consumed = self._repo(self.repository.consume_nonce, device_id, nonce, nonce_expires)
        if not consumed:
            raise HTTPException(409, "Cette demande a déjà été utilisée.")
        expires = now + self.ACCESS_TOKEN_TTL_SECONDS
        token = jwt.encode({
            "iss": "oria-code-runtime",
            "aud": "oria-code-runtime",
            "sub": device_id,
            "uid": str(device.get("user_id")),
            "scope": ["runtime:connect"],
            "iat": now,
            "nbf": now,
            "exp": expires,
            "jti": str(uuid4()),
        }, self.jwt_secret, algorithm="HS256")
        touched = self._repo(self.repository.touch_device, device_id, str(device.get("user_id")))
        if not touched:
            raise HTTPException(401, "Cet appareil a été révoqué pendant l'authentification.")
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": self.ACCESS_TOKEN_TTL_SECONDS,
            "server_public_key": _b64url_encode(public_server_key),
            "device_id": device_id,
        }

    def authenticate_access_token(self, token: str) -> dict[str, Any]:
        if len(self.jwt_secret) < 32:
            raise HTTPException(503, "L'authentification du Runtime n'est pas configurée côté serveur.")
        try:
            claims = jwt.decode(
                token,
                self.jwt_secret,
                algorithms=["HS256"],
                issuer="oria-code-runtime",
                audience="oria-code-runtime",
                options={"require": ["exp", "iat", "nbf", "sub", "uid", "jti"]},
            )
        except jwt.PyJWTError as exc:
            raise HTTPException(401, "Le jeton Runtime est invalide ou expiré.") from exc
        if "runtime:connect" not in claims.get("scope", []):
            raise HTTPException(403, "Le jeton ne possède pas le droit de connexion Runtime.")
        device_id = self._uuid(claims.get("sub", ""), "appareil")
        user_id = self._uuid(claims.get("uid", ""), "utilisateur")
        device = self._repo(self.repository.get_device, device_id, user_id)
        if not device or device.get("status") != "active":
            raise HTTPException(401, "L'appareil Runtime a été révoqué ou n'existe plus.")
        device["token_expires_at"] = claims.get("exp")
        return device

    def touch_device(self, device_id: str, user_id: str) -> None:
        updated = self._repo(self.repository.touch_device, device_id, user_id)
        if not updated:
            raise HTTPException(401, "L'appareil Runtime n'est plus actif.")

    def enqueue_message(
        self,
        *,
        device_id: str,
        user_id: str,
        message_type: str,
        payload: dict[str, Any],
        idempotency_key: str,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        device = self._uuid(device_id, "appareil")
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet") if project_id else None
        kind = str(message_type or "").strip()
        key = str(idempotency_key or "").strip()
        if kind not in _MESSAGE_TYPES:
            raise HTTPException(422, "Type de message Runtime non autorisé.")
        if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
            raise HTTPException(422, "Clé d'idempotence Runtime invalide.")
        if not isinstance(payload, dict) or len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > 64 * 1024:
            raise HTTPException(413, "Le contenu du message Runtime est invalide ou trop volumineux.")
        message_id = str(uuid4())
        canonical = canonical_runtime_message(message_id, device, project, kind, payload)
        try:
            signature = _b64url_encode(self._load_device_signing_key().sign(canonical))
        except HTTPException:
            raise
        row = self._repo(
            self.repository.enqueue_message,
            message_id=message_id,
            device_id=device,
            user_id=owner,
            project_id=project,
            message_type=kind,
            payload=payload,
            idempotency_key=key,
            signature=signature,
        )
        return row

    def pending_messages(self, device_id: str, user_id: str, after_sequence: int) -> list[dict[str, Any]]:
        if isinstance(after_sequence, bool) or int(after_sequence) < 0:
            raise HTTPException(422, "Curseur Runtime invalide.")
        return self._repo(
            self.repository.list_unacked_messages,
            device_id,
            user_id,
            after_sequence=int(after_sequence),
            limit=50,
        )

    def acknowledge_message(self, device_id: str, user_id: str, sequence: int) -> int:
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise HTTPException(422, "Accusé de réception Runtime invalide.")
        return self._repo(self.repository.acknowledge_message, device_id, user_id, sequence)

    def server_time(self) -> int:
        return int(self.clock())
