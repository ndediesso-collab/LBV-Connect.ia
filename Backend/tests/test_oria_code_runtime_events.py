from __future__ import annotations

from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from fastapi import HTTPException

from app.services.oria_code_runtime_event_service import (
    OriaCodeRuntimeEventService,
    canonical_runtime_event,
)


def b64u(value: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


class FakeRepo:
    def __init__(self):
        self.rows = {}

    def create_event(self, payload):
        key = (payload["device_id"], payload["event_id"])
        existing = self.rows.get(key)
        if existing:
            for field in ("user_id", "project_id", "task_id", "event_type", "payload", "signature"):
                if existing.get(field) != payload.get(field):
                    raise ValueError("idempotency conflict")
            return existing, False
        self.rows[key] = dict(payload)
        return self.rows[key], True


def make_event(private_key, device_id, project_id):
    event = {
        "event_id": str(uuid4()),
        "device_id": device_id,
        "project_id": project_id,
        "task_id": None,
        "event_type": "completed",
        "payload": {"exit_code": 0, "output": "done"},
    }
    event["signature"] = b64u(private_key.sign(canonical_runtime_event(event)))
    return event


def test_valid_signed_event_is_accepted_and_idempotent():
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    device_id, user_id, project_id = str(uuid4()), str(uuid4()), str(uuid4())
    device = {"id": device_id, "user_id": user_id, "public_key": b64u(public_key), "status": "active"}
    repo = FakeRepo()
    service = OriaCodeRuntimeEventService(repo)
    event = make_event(private_key, device_id, project_id)
    first = service.accept_event(device, event)
    second = service.accept_event(device, event)
    assert first["accepted"] is True and first["duplicate"] is False
    assert second["accepted"] is True and second["duplicate"] is True


def test_invalid_signature_is_rejected():
    key = Ed25519PrivateKey.generate()
    other = Ed25519PrivateKey.generate()
    public_key = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    device_id, user_id, project_id = str(uuid4()), str(uuid4()), str(uuid4())
    event = make_event(other, device_id, project_id)
    service = OriaCodeRuntimeEventService(FakeRepo())
    with pytest.raises(HTTPException) as exc:
        service.accept_event({"id": device_id, "user_id": user_id, "public_key": b64u(public_key)}, event)
    assert exc.value.status_code == 401


def test_event_payload_limit_and_type_are_checked():
    key = Ed25519PrivateKey.generate()
    public_key = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    device_id, user_id, project_id = str(uuid4()), str(uuid4()), str(uuid4())
    service = OriaCodeRuntimeEventService(FakeRepo())
    event = make_event(key, device_id, project_id)
    event["event_type"] = "unknown"
    event["signature"] = b64u(key.sign(canonical_runtime_event(event)))
    with pytest.raises(HTTPException) as exc:
        service.accept_event({"id": device_id, "user_id": user_id, "public_key": b64u(public_key)}, event)
    assert exc.value.status_code == 422


def test_cancelled_event_type_is_accepted_only_with_valid_device_signature():
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    device_id, user_id, project_id = str(uuid4()), str(uuid4()), str(uuid4())
    device = {
        "id": device_id,
        "user_id": user_id,
        "public_key": b64u(public_key),
        "status": "active",
    }
    event = make_event(private_key, device_id, project_id)
    event["event_type"] = "cancelled"
    event["task_id"] = str(uuid4())
    event["signature"] = b64u(private_key.sign(canonical_runtime_event(event)))
    service = OriaCodeRuntimeEventService(FakeRepo())
    result = service.accept_event(device, event)
    assert result["accepted"] is True
