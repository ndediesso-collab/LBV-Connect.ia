from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.repositories.oria_code_runtime_lease_repository import OriaCodeRuntimeLeaseConflictError
from app.services.oria_code_runtime_lease_service import OriaCodeRuntimeLeaseService

OWNER = str(uuid4())
DEVICE = str(uuid4())
PROJECT = str(uuid4())
TOKEN = str(uuid4())


class FakeLeaseRepository:
    def __init__(self):
        self.lease = None

    def acquire(self, **kwargs):
        if self.lease and self.lease["project_id"] == kwargs["project_id"]:
            if self.lease["lease_token"] != kwargs["lease_token"]:
                raise OriaCodeRuntimeLeaseConflictError("locked")
        self.lease = dict(kwargs)
        return {**self.lease, "expires_at": "2026-12-09T23:59:00Z"}

    def renew(self, **kwargs):
        if not self.lease or self.lease["lease_token"] != kwargs["lease_token"]:
            raise OriaCodeRuntimeLeaseConflictError("lost")
        self.lease.update(kwargs)
        return {**self.lease, "expires_at": "2026-12-09T23:59:00Z"}

    def release(self, **kwargs):
        if self.lease and self.lease["lease_token"] == kwargs["lease_token"]:
            self.lease = None
            return True
        return False


def device():
    return {"id": DEVICE, "user_id": OWNER, "status": "active"}


def test_acquire_renew_and_release_project_lease():
    repo = FakeLeaseRepository()
    service = OriaCodeRuntimeLeaseService(repo)
    payload = {"project_id": PROJECT, "lease_token": TOKEN, "ttl_seconds": 90}
    assert service.acquire(device(), payload)["lease"]["lease_token"] == TOKEN
    assert service.renew(device(), payload)["lease"]["project_id"] == PROJECT
    assert service.release(device(), payload)["released"] is True


def test_different_device_token_cannot_take_active_project_lease():
    repo = FakeLeaseRepository()
    service = OriaCodeRuntimeLeaseService(repo)
    service.acquire(device(), {"project_id": PROJECT, "lease_token": TOKEN, "ttl_seconds": 90})
    with pytest.raises(HTTPException) as exc:
        service.acquire(device(), {"project_id": PROJECT, "lease_token": str(uuid4()), "ttl_seconds": 90})
    assert exc.value.status_code == 409


def test_lease_ttl_is_bounded():
    service = OriaCodeRuntimeLeaseService(FakeLeaseRepository())
    with pytest.raises(HTTPException) as exc:
        service.acquire(device(), {"project_id": PROJECT, "lease_token": TOKEN, "ttl_seconds": 5})
    assert exc.value.status_code == 422
