"""Supabase RPC persistence for Oria Code project write leases."""
from __future__ import annotations

from typing import Any
from uuid import UUID


class OriaCodeRuntimeLeaseRepositoryError(RuntimeError):
    pass


class OriaCodeRuntimeLeaseConflictError(RuntimeError):
    pass


class OriaCodeRuntimeLeaseRepository:
    ACQUIRE_RPC = "oria_code_runtime_acquire_project_lease"
    RENEW_RPC = "oria_code_runtime_renew_project_lease"
    RELEASE_RPC = "oria_code_runtime_release_project_lease"

    def __init__(self, client: Any | None = None):
        if client is None:
            from app.core.supabase import supabase as default_supabase
            client = default_supabase
        self.client = client

    @staticmethod
    def _uuid(value: str, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f"Identifiant {label} invalide.") from exc

    @staticmethod
    def _data(response: Any) -> Any:
        if isinstance(response, dict):
            return response.get("data", response)
        return getattr(response, "data", response)

    @classmethod
    def _execute_rpc(cls, query: Any, operation: str) -> Any:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                detail = str(error).lower()
                if "runtime_project_lease_held" in detail:
                    raise OriaCodeRuntimeLeaseConflictError("Le projet est déjà verrouillé par un autre appareil.")
                if "runtime_project_lease_lost" in detail:
                    raise OriaCodeRuntimeLeaseConflictError("Le verrou du projet a expiré ou a été remplacé.")
                raise OriaCodeRuntimeLeaseRepositoryError(f"Supabase a refusé {operation}.")
            return cls._data(response)
        except (OriaCodeRuntimeLeaseConflictError, OriaCodeRuntimeLeaseRepositoryError):
            raise
        except Exception as exc:
            detail = str(exc).lower()
            if "runtime_project_lease_held" in detail or "runtime_project_lease_lost" in detail:
                raise OriaCodeRuntimeLeaseConflictError("Le verrou du projet est indisponible.") from exc
            raise OriaCodeRuntimeLeaseRepositoryError(f"Échec du verrouillage Runtime ({operation}).") from exc

    def acquire(self, *, user_id: str, project_id: str, device_id: str, lease_token: str, ttl_seconds: int) -> dict[str, Any]:
        params = {
            "p_user_id": self._uuid(user_id, "utilisateur"),
            "p_project_id": self._uuid(project_id, "projet"),
            "p_device_id": self._uuid(device_id, "appareil"),
            "p_lease_token": self._uuid(lease_token, "verrou"),
            "p_ttl_seconds": int(ttl_seconds),
        }
        data = self._execute_rpc(self.client.rpc(self.ACQUIRE_RPC, params), "acquisition du verrou")
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict) or str(data.get("project_id")) != params["p_project_id"]:
            raise OriaCodeRuntimeLeaseRepositoryError("Supabase n'a pas confirmé le verrou du projet.")
        return data

    def renew(self, *, user_id: str, project_id: str, device_id: str, lease_token: str, ttl_seconds: int) -> dict[str, Any]:
        params = {
            "p_user_id": self._uuid(user_id, "utilisateur"),
            "p_project_id": self._uuid(project_id, "projet"),
            "p_device_id": self._uuid(device_id, "appareil"),
            "p_lease_token": self._uuid(lease_token, "verrou"),
            "p_ttl_seconds": int(ttl_seconds),
        }
        data = self._execute_rpc(self.client.rpc(self.RENEW_RPC, params), "renouvellement du verrou")
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict) or str(data.get("project_id")) != params["p_project_id"]:
            raise OriaCodeRuntimeLeaseRepositoryError("Le renouvellement du verrou n'a pas été confirmé.")
        return data

    def release(self, *, user_id: str, project_id: str, device_id: str, lease_token: str) -> bool:
        params = {
            "p_user_id": self._uuid(user_id, "utilisateur"),
            "p_project_id": self._uuid(project_id, "projet"),
            "p_device_id": self._uuid(device_id, "appareil"),
            "p_lease_token": self._uuid(lease_token, "verrou"),
        }
        data = self._execute_rpc(self.client.rpc(self.RELEASE_RPC, params), "libération du verrou")
        if isinstance(data, list):
            data = data[0] if data else None
        return bool(data.get("released")) if isinstance(data, dict) else False
