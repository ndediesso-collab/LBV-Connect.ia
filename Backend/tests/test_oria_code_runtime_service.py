from __future__ import annotations

import base64
import hashlib
import time
from datetime import datetime, timezone
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException

from app.repositories.oria_code_runtime_repository import OriaCodeRuntimeRepositoryError
from app.services.oria_code_runtime_service import (
    OriaCodeRuntimeService,
    _b64url_encode,
    canonical_device_token_message,
    canonical_runtime_message,
)

USER_ID = "11111111-1111-4111-8111-111111111111"
DEVICE_ID = "22222222-2222-4222-8222-222222222222"
PROJECT_ID = "33333333-3333-4333-8333-333333333333"


class FakeRepository:
    def __init__(self):
        self.enrollments = {}
        self.devices = {}
        self.nonces = set()
        self.messages = {}

    def create_enrollment(self, user_id, token_hash, expires_at):
        row = {"id": str(uuid4()), "user_id": user_id, "expires_at": expires_at}
        self.enrollments[token_hash] = {**row, "consumed": False}
        return row

    def redeem_enrollment(self, *, token_hash, device_name, platform, runtime_version, public_key, key_fingerprint):
        enrollment = self.enrollments.get(token_hash)
        if not enrollment or enrollment["consumed"]:
            return None
        expires = datetime.fromisoformat(enrollment["expires_at"])
        if expires <= datetime.now(timezone.utc):
            return None
        enrollment["consumed"] = True
        row = {
            "id": DEVICE_ID,
            "user_id": enrollment["user_id"],
            "device_name": device_name,
            "platform": platform,
            "runtime_version": runtime_version,
            "public_key": public_key,
            "key_fingerprint": key_fingerprint,
            "status": "active",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "ack_cursor": 0,
            "next_cursor": 0,
        }
        self.devices[row["id"]] = row
        return row

    def list_devices(self, user_id):
        return [x for x in self.devices.values() if x["user_id"] == user_id]

    def get_device(self, device_id, user_id=None):
        row = self.devices.get(str(device_id))
        if not row or (user_id is not None and row["user_id"] != user_id):
            return None
        return dict(row)

    def revoke_device(self, user_id, device_id):
        row = self.get_device(device_id, user_id)
        if not row:
            return None
        self.devices[str(device_id)]["status"] = "revoked"
        self.devices[str(device_id)]["revoked_at"] = datetime.now(timezone.utc).isoformat()
        return self.devices[str(device_id)]

    def consume_nonce(self, device_id, nonce, expires_at):
        key = (str(device_id), nonce)
        if key in self.nonces:
            return False
        row = self.get_device(device_id)
        if not row or row["status"] != "active":
            return False
        self.nonces.add(key)
        return True

    def touch_device(self, device_id, user_id):
        row = self.get_device(device_id, user_id)
        if not row or row["status"] != "active":
            return False
        self.devices[str(device_id)]["last_seen_at"] = datetime.now(timezone.utc).isoformat()
        return True

    def enqueue_message(self, *, message_id, device_id, user_id, project_id, message_type, payload, idempotency_key, signature):
        row = self.get_device(device_id, user_id)
        if not row or row["status"] != "active":
            raise RuntimeError("device inactive")
        for existing in self.messages.values():
            if existing["device_id"] == device_id and existing["idempotency_key"] == idempotency_key:
                if (existing["project_id"], existing["message_type"], existing["payload"]) != (project_id, message_type, payload):
                    raise OriaCodeRuntimeRepositoryError("idempotency conflict")
                return dict(existing)
        sequence = self.devices[str(device_id)]["next_cursor"] + 1
        self.devices[str(device_id)]["next_cursor"] = sequence
        row = {
            "id": message_id, "device_id": device_id, "user_id": user_id,
            "project_id": project_id, "sequence": sequence,
            "message_type": message_type, "payload": payload,
            "idempotency_key": idempotency_key, "signature": signature,
            "created_at": datetime.now(timezone.utc).isoformat(), "acked_at": None,
        }
        self.messages[message_id] = row
        return dict(row)

    def list_unacked_messages(self, device_id, user_id, *, after_sequence, limit=50):
        rows = [x for x in self.messages.values()
                if x["device_id"] == device_id and x["user_id"] == user_id
                and x["acked_at"] is None and x["sequence"] > after_sequence]
        return [dict(x) for x in sorted(rows, key=lambda x: x["sequence"])[:limit]]

    def acknowledge_message(self, device_id, user_id, sequence):
        row = next((x for x in self.messages.values() if x["device_id"] == device_id
                    and x["user_id"] == user_id and x["sequence"] == sequence), None)
        if row is None:
            raise RuntimeError("message not found")
        row["acked_at"] = row["acked_at"] or datetime.now(timezone.utc).isoformat()
        device = self.devices[device_id]
        cursor = int(device["ack_cursor"])
        while any(x["device_id"] == device_id and x["sequence"] == cursor + 1 and x["acked_at"] for x in self.messages.values()):
            cursor += 1
        device["ack_cursor"] = cursor
        return cursor


def make_keys():
    private = Ed25519PrivateKey.generate()
    raw_private = private.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    raw_public = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return private, _b64url_encode(raw_private), _b64url_encode(raw_public)


def make_service(repo=None, clock=None):
    _, signing_seed, _ = make_keys()
    return OriaCodeRuntimeService(
        repository=repo or FakeRepository(),
        jwt_secret="test-only-secret-that-is-at-least-32-bytes",
        message_signing_key=signing_seed,
        clock=clock,
    )


def test_enrollment_secret_is_returned_once_but_only_hash_is_persisted():
    repo = FakeRepository()
    service = make_service(repo)
    result = service.create_enrollment(USER_ID)
    token = result["enrollment_token"]
    assert len(token) >= 32
    assert hashlib.sha256(token.encode()).hexdigest() in repo.enrollments
    assert token not in repo.enrollments
    assert result["expires_in"] == 900


def test_enrollment_redeems_once_and_stores_only_public_device_key():
    repo = FakeRepository()
    service = make_service(repo)
    enrollment = service.create_enrollment(USER_ID)
    _, _, public_key = make_keys()
    device = service.redeem_enrollment({
        "enrollment_token": enrollment["enrollment_token"],
        "device_name": "LENOVO-PC",
        "platform": "windows",
        "runtime_version": "0.1.0",
        "public_key": public_key,
    })
    assert device["id"] == DEVICE_ID
    assert device["status"] == "active"
    assert "public_key" not in device
    with pytest.raises(HTTPException) as error:
        service.redeem_enrollment({
            "enrollment_token": enrollment["enrollment_token"],
            "device_name": "LENOVO-PC",
            "platform": "windows",
            "runtime_version": "0.1.0",
            "public_key": public_key,
        })
    assert error.value.status_code == 410


def test_enrollment_rejects_non_windows_and_invalid_public_key():
    repo = FakeRepository()
    service = make_service(repo)
    enrollment = service.create_enrollment(USER_ID)
    _, _, public_key = make_keys()
    base = {
        "enrollment_token": enrollment["enrollment_token"],
        "device_name": "LENOVO-PC",
        "platform": "linux",
        "runtime_version": "0.1.0",
        "public_key": public_key,
    }
    with pytest.raises(HTTPException) as error:
        service.redeem_enrollment(base)
    assert error.value.status_code == 422
    base["platform"] = "windows"
    base["public_key"] = "not-a-key"
    with pytest.raises(HTTPException) as error:
        service.redeem_enrollment(base)
    assert error.value.status_code == 422


def test_device_signature_issues_short_lived_token_and_blocks_replayed_nonce():
    repo = FakeRepository()
    service = make_service(repo)
    device_private, _, public_key = make_keys()
    enrollment = service.create_enrollment(USER_ID)
    device = service.redeem_enrollment({
        "enrollment_token": enrollment["enrollment_token"],
        "device_name": "LENOVO-PC", "platform": "windows",
        "runtime_version": "0.1.0", "public_key": public_key,
    })
    timestamp = int(time.time())
    nonce = "0123456789abcdef0123456789abcdef"
    signature = _b64url_encode(device_private.sign(canonical_device_token_message(device["id"], timestamp, nonce)))
    request = {"device_id": device["id"], "timestamp": timestamp, "nonce": nonce, "signature": signature}
    result = service.issue_access_token(request)
    claims = jwt.decode(
        result["access_token"], service.jwt_secret,
        algorithms=["HS256"], issuer="oria-code-runtime", audience="oria-code-runtime",
    )
    assert claims["sub"] == device["id"]
    assert claims["uid"] == USER_ID
    assert claims["exp"] - claims["iat"] == 300
    assert len(result["server_public_key"]) == 43
    with pytest.raises(HTTPException) as error:
        service.issue_access_token(request)
    assert error.value.status_code == 409


def test_server_configuration_failure_does_not_consume_device_nonce():
    repo = FakeRepository()
    device_private, _, public_key = make_keys()
    enrollment_service = make_service(repo)
    enrollment = enrollment_service.create_enrollment(USER_ID)
    device = enrollment_service.redeem_enrollment({
        "enrollment_token": enrollment["enrollment_token"],
        "device_name": "LENOVO-PC", "platform": "windows",
        "runtime_version": "0.1.0", "public_key": public_key,
    })
    service = OriaCodeRuntimeService(
        repository=repo,
        jwt_secret="",
        message_signing_key="",
    )
    timestamp = int(time.time())
    nonce = "config-missing-nonce-0123456789"
    signature = _b64url_encode(device_private.sign(
        canonical_device_token_message(device["id"], timestamp, nonce)
    ))
    with pytest.raises(HTTPException) as error:
        service.issue_access_token({
            "device_id": device["id"], "timestamp": timestamp,
            "nonce": nonce, "signature": signature,
        })
    assert error.value.status_code == 503
    assert (device["id"], nonce) not in repo.nonces


def test_invalid_signature_and_stale_timestamp_are_rejected():
    repo = FakeRepository()
    service = make_service(repo)
    _, _, public_key = make_keys()
    enrollment = service.create_enrollment(USER_ID)
    device = service.redeem_enrollment({
        "enrollment_token": enrollment["enrollment_token"],
        "device_name": "LENOVO-PC", "platform": "windows",
        "runtime_version": "0.1.0", "public_key": public_key,
    })
    timestamp = int(time.time())
    request = {
        "device_id": device["id"], "timestamp": timestamp,
        "nonce": "0123456789abcdef0123456789abcdef", "signature": _b64url_encode(b"x" * 64),
    }
    with pytest.raises(HTTPException) as error:
        service.issue_access_token(request)
    assert error.value.status_code == 401
    request["timestamp"] = timestamp - 1000
    with pytest.raises(HTTPException) as error:
        service.issue_access_token(request)
    assert error.value.status_code == 401


def test_revocation_invalidates_existing_access_token():
    repo = FakeRepository()
    service = make_service(repo)
    device_private, _, public_key = make_keys()
    enrollment = service.create_enrollment(USER_ID)
    device = service.redeem_enrollment({
        "enrollment_token": enrollment["enrollment_token"],
        "device_name": "LENOVO-PC", "platform": "windows",
        "runtime_version": "0.1.0", "public_key": public_key,
    })
    timestamp = int(time.time())
    nonce = "abcdef0123456789abcdef0123456789"
    signature = _b64url_encode(device_private.sign(canonical_device_token_message(device["id"], timestamp, nonce)))
    token = service.issue_access_token({"device_id": device["id"], "timestamp": timestamp, "nonce": nonce, "signature": signature})["access_token"]
    service.revoke_device(USER_ID, device["id"])
    with pytest.raises(HTTPException) as error:
        service.authenticate_access_token(token)
    assert error.value.status_code == 401


def test_message_signature_queue_and_ack_cursor_are_durable_and_ordered():
    repo = FakeRepository()
    service = make_service(repo)
    device_private, _, public_key = make_keys()
    enrollment = service.create_enrollment(USER_ID)
    device = service.redeem_enrollment({
        "enrollment_token": enrollment["enrollment_token"],
        "device_name": "LENOVO-PC", "platform": "windows",
        "runtime_version": "0.1.0", "public_key": public_key,
    })
    first = service.enqueue_message(
        device_id=device["id"], user_id=USER_ID, project_id=PROJECT_ID,
        message_type="task", payload={"task_id": "task-123", "operation": "inspect"},
        idempotency_key="task-key-0001",
    )
    signature = base64.urlsafe_b64decode(first["signature"] + "=" * (-len(first["signature"]) % 4))
    server_public = service._load_device_signing_key().public_key()
    server_public.verify(signature, canonical_runtime_message(
        first["id"], device["id"], PROJECT_ID, "task",
        {"task_id": "task-123", "operation": "inspect"},
    ))
    second = service.enqueue_message(
        device_id=device["id"], user_id=USER_ID, project_id=PROJECT_ID,
        message_type="cancel", payload={"task_id": "task-123"},
        idempotency_key="task-key-0002",
    )
    assert first["sequence"] == 1 and second["sequence"] == 2
    pending = service.pending_messages(device["id"], USER_ID, 0)
    assert [x["sequence"] for x in pending] == [1, 2]
    # An out-of-order ACK does not skip the missing first message.
    assert service.acknowledge_message(device["id"], USER_ID, 2) == 0
    assert service.acknowledge_message(device["id"], USER_ID, 1) == 2
    assert service.pending_messages(device["id"], USER_ID, 0) == []


def test_idempotency_reuses_existing_message_and_rejects_payload_conflict():
    repo = FakeRepository()
    service = make_service(repo)
    _, _, public_key = make_keys()
    enrollment = service.create_enrollment(USER_ID)
    device = service.redeem_enrollment({
        "enrollment_token": enrollment["enrollment_token"],
        "device_name": "LENOVO-PC", "platform": "windows",
        "runtime_version": "0.1.0", "public_key": public_key,
    })
    args = {
        "device_id": device["id"], "user_id": USER_ID, "project_id": None,
        "message_type": "ping", "payload": {"ping": 1},
        "idempotency_key": "ping-key-0001",
    }
    first = service.enqueue_message(**args)
    second = service.enqueue_message(**args)
    assert first["id"] == second["id"]
    assert first["sequence"] == second["sequence"] == 1
    args["payload"] = {"ping": 2}
    with pytest.raises(HTTPException) as error:
        service.enqueue_message(**args)
    # The repository raises on a conflicting duplicate; the service masks it safely.
    assert error.value.status_code == 503
