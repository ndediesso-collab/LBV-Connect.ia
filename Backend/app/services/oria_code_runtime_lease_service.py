"""Validation and orchestration for single-writer Runtime project leases."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import HTTPException

from app.repositories.oria_code_runtime_lease_repository import (
    OriaCodeRuntimeLeaseConflictError,
    OriaCodeRuntimeLeaseRepository,
    OriaCodeRuntimeLeaseRepositoryError,
)


class OriaCodeRuntimeLeaseService:
    MIN_TTL_SECONDS = 45
    MAX_TTL_SECONDS = 300

    def __init__(self, repository: OriaCodeRuntimeLeaseRepository | None = None):
        self.repository = repository or OriaCodeRuntimeLeaseRepository()

    @staticmethod
    def _uuid(value: Any, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, f"Identifiant {label} invalide.") from exc

    @classmethod
    def _ttl(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or not cls.MIN_TTL_SECONDS <= value <= cls.MAX_TTL_SECONDS:
            raise HTTPException(422, "Durée de verrouillage invalide.")
        return value

    def _call(self, method: str, device: dict[str, Any], payload: dict[str, Any]):
        user_id = self._uuid(device.get("user_id"), "utilisateur")
        device_id = self._uuid(device.get("id"), "appareil")
        project_id = self._uuid(payload.get("project_id"), "projet")
        lease_token = self._uuid(payload.get("lease_token"), "verrou")
        ttl = self._ttl(payload.get("ttl_seconds", 90)) if method != "release" else 90
        try:
            if method == "acquire":
                lease = self.repository.acquire(
                    user_id=user_id, project_id=project_id, device_id=device_id,
                    lease_token=lease_token, ttl_seconds=ttl,
                )
                return {"lease": lease}
            if method == "renew":
                lease = self.repository.renew(
                    user_id=user_id, project_id=project_id, device_id=device_id,
                    lease_token=lease_token, ttl_seconds=ttl,
                )
                return {"lease": lease}
            released = self.repository.release(
                user_id=user_id, project_id=project_id, device_id=device_id,
                lease_token=lease_token,
            )
            return {"released": released}
        except OriaCodeRuntimeLeaseConflictError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OriaCodeRuntimeLeaseRepositoryError as exc:
            raise HTTPException(503, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    def acquire(self, device: dict[str, Any], payload: dict[str, Any]):
        return self._call("acquire", device, payload)

    def renew(self, device: dict[str, Any], payload: dict[str, Any]):
        return self._call("renew", device, payload)

    def release(self, device: dict[str, Any], payload: dict[str, Any]):
        return self._call("release", device, payload)
