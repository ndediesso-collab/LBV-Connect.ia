from __future__ import annotations

import secrets
import time
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .crypto import b64u_encode, canonical_device_token_message, raw_public_key


class OriaBackendClient:
    def __init__(self, backend_url: str, *, timeout: float = 30.0):
        self.backend_url = backend_url.rstrip("/")
        self.http = httpx.Client(timeout=httpx.Timeout(timeout, connect=10), follow_redirects=False)
        self._access_token: str | None = None
        self._expires_at = 0
        self.server_public_key: str | None = None

    def close(self):
        self.http.close()

    def enroll(self, enrollment_token: str, device_name: str, private_key: Ed25519PrivateKey, runtime_version: str) -> dict:
        response = self.http.post(self.backend_url + "/oria-code/runtime/enroll", json={
            "enrollment_token": enrollment_token,
            "device_name": device_name,
            "platform": "windows",
            "runtime_version": runtime_version,
            "public_key": b64u_encode(raw_public_key(private_key)),
        })
        self._raise(response)
        body = response.json()
        device = body.get("device") if isinstance(body, dict) else None
        if not isinstance(device, dict) or not device.get("id"):
            raise RuntimeError("Le serveur Oria n'a pas confirmé l'appairage de cet ordinateur.")
        return device

    def access_token(self, device_id: str, private_key: Ed25519PrivateKey, *, force: bool = False) -> str:
        if not force and self._access_token and time.time() < self._expires_at - 30:
            return self._access_token
        timestamp = int(time.time())
        nonce = secrets.token_urlsafe(24)
        signature = private_key.sign(canonical_device_token_message(device_id, timestamp, nonce))
        response = self.http.post(self.backend_url + "/oria-code/runtime/token", json={
            "device_id": device_id,
            "timestamp": timestamp,
            "nonce": nonce,
            "signature": b64u_encode(signature),
        })
        self._raise(response)
        body = response.json()
        token = body.get("access_token") if isinstance(body, dict) else None
        server_key = body.get("server_public_key") if isinstance(body, dict) else None
        if not isinstance(token, str) or not isinstance(server_key, str):
            raise RuntimeError("Le serveur Oria n'a pas confirmé l'authentification Runtime.")
        self._access_token = token
        self._expires_at = time.time() + int(body.get("expires_in") or 300)
        self.server_public_key = server_key
        return token

    def post_event(self, event: dict, device_id: str, private_key: Ed25519PrivateKey):
        token = self.access_token(device_id, private_key, force=True)
        payload = dict(event)
        payload["signature"] = b64u_encode(private_key.sign(_canonical_event(payload)))
        response = self.http.post(
            self.backend_url + "/oria-code/runtime/events",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        )
        self._raise(response)
        return response.json()

    @staticmethod
    def _raise(response: httpx.Response):
        if response.is_error:
            # Never surface upstream response bodies, which may contain internal details.
            raise RuntimeError(f"Le service Oria a répondu avec le statut HTTP {response.status_code}.")


def _canonical_event(event: dict) -> bytes:
    import json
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


def websocket_url(backend_url: str) -> str:
    parsed = urlparse(backend_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return urlunparse((scheme, parsed.netloc, "/oria-code/runtime/ws", "", "", ""))
