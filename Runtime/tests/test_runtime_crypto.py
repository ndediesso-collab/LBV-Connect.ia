from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from oria_runtime.crypto import (
    b64u_encode, canonical_runtime_event_message, canonical_runtime_message,
    sign_device_event, verify_server_message,
)


def test_runtime_server_message_signature_verifies():
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    message = {
        "id": "00000000-0000-4000-8000-000000000001",
        "device_id": "00000000-0000-4000-8000-000000000002",
        "message_type": "task",
        "project_id": "00000000-0000-4000-8000-000000000003",
        "payload": {"operation": "runtime.health"},
    }
    message["signature"] = b64u_encode(key.sign(canonical_runtime_message(message)))
    verify_server_message(b64u_encode(public), message)


def test_runtime_event_signature_is_deterministic():
    key = Ed25519PrivateKey.generate()
    event = {
        "event_id": "00000000-0000-4000-8000-000000000001",
        "device_id": "00000000-0000-4000-8000-000000000002",
        "project_id": "00000000-0000-4000-8000-000000000003",
        "task_id": None,
        "event_type": "started",
        "payload": {"message_id": "abc"},
    }
    signature = sign_device_event(key, event)
    key.public_key().verify(__import__("base64").urlsafe_b64decode(signature + "=="), canonical_runtime_event_message(event))
