"""Supabase persistence and scoped Storage URLs for Runtime file synchronization."""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote, urljoin
from uuid import UUID


class OriaCodeRuntimeSyncRepositoryError(RuntimeError):
    pass


class OriaCodeRuntimeSyncConflictError(RuntimeError):
    pass


class OriaCodeRuntimeSyncRepository:
    BUCKET = "oria-code"
    PROJECTS = "oria_code_projects"
    CHECKPOINTS = "oria_code_runtime_checkpoints"
    COMMIT_RPC = "oria_code_runtime_commit_checkpoint"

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
    def _dict(cls, value: Any) -> dict[str, Any]:
        data = cls._data(value)
        if isinstance(data, dict):
            return data
        if hasattr(data, "model_dump"):
            return data.model_dump()
        if hasattr(data, "dict"):
            return data.dict()
        if hasattr(data, "__dict__"):
            return {key: val for key, val in vars(data).items() if not key.startswith("_")}
        return {}

    @classmethod
    def _rows(cls, response: Any) -> list[dict[str, Any]]:
        data = cls._data(response)
        if isinstance(data, dict):
            return [data]
        if isinstance(data, (list, tuple)):
            return [item if isinstance(item, dict) else cls._dict(item) for item in data]
        return []

    @classmethod
    def _execute(cls, query: Any, operation: str) -> list[dict[str, Any]]:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                raise OriaCodeRuntimeSyncRepositoryError(f"Supabase a refusé {operation}.")
            return cls._rows(response)
        except OriaCodeRuntimeSyncRepositoryError:
            raise
        except Exception as exc:
            raise OriaCodeRuntimeSyncRepositoryError(f"Échec de persistance Runtime ({operation}).") from exc

    @classmethod
    def _execute_rpc(cls, query: Any, operation: str) -> Any:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                detail = str(error).lower()
                if "runtime_checkpoint_conflict" in detail:
                    raise OriaCodeRuntimeSyncConflictError("Un autre appareil a créé un checkpoint plus récent.")
                raise OriaCodeRuntimeSyncRepositoryError(f"Supabase a refusé {operation}.")
            return cls._data(response)
        except (OriaCodeRuntimeSyncConflictError, OriaCodeRuntimeSyncRepositoryError):
            raise
        except Exception as exc:
            detail = str(exc).lower()
            if "runtime_checkpoint_conflict" in detail:
                raise OriaCodeRuntimeSyncConflictError("Un autre appareil a créé un checkpoint plus récent.") from exc
            raise OriaCodeRuntimeSyncRepositoryError(f"Échec de persistance Runtime ({operation}).") from exc

    def get_project(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        rows = self._execute(
            self.client.table(self.PROJECTS).select("*").eq("id", project).eq("user_id", owner).limit(1),
            "lecture projet",
        )
        return rows[0] if rows else None

    def get_latest_checkpoint(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        rows = self._execute(
            self.client.table(self.CHECKPOINTS).select("*")
            .eq("user_id", owner).eq("project_id", project)
            .order("version_no", desc=True).limit(1),
            "lecture dernier checkpoint",
        )
        return rows[0] if rows else None

    def get_checkpoint_by_request(self, device_id: str, request_id: str) -> dict[str, Any] | None:
        device = self._uuid(device_id, "appareil")
        request = self._uuid(request_id, "requête")
        rows = self._execute(
            self.client.table(self.CHECKPOINTS).select("*")
            .eq("device_id", device).eq("request_id", request).limit(1),
            "reconciliation requête checkpoint",
        )
        return rows[0] if rows else None

    def create_signed_upload_url(self, storage_path: str) -> str:
        try:
            response = self.client.storage.from_(self.BUCKET).create_signed_upload_url(
                storage_path, options={"upsert": "false"}
            )
            data = self._dict(response)
            signed_url = data.get("signedURL") or data.get("signedUrl") or data.get("signed_url") or data.get("url")
            if isinstance(signed_url, str) and signed_url:
                base = os.getenv("NEXT_PUBLIC_SUPABASE_URL", "").rstrip("/") + "/"
                return urljoin(base, signed_url)
            token = data.get("token")
            base_url = os.getenv("NEXT_PUBLIC_SUPABASE_URL", "").strip().rstrip("/")
            if not isinstance(token, str) or not token or not base_url:
                raise ValueError("Réponse d'URL signée incomplète.")
            encoded_path = quote(storage_path, safe="/")
            return f"{base_url}/storage/v1/object/upload/sign/{self.BUCKET}/{encoded_path}?token={quote(token, safe='')}"
        except Exception as exc:
            raise OriaCodeRuntimeSyncRepositoryError("Impossible de préparer un transfert sécurisé vers Oria Storage.") from exc

    def download_object(self, storage_path: str) -> bytes:
        try:
            payload = self.client.storage.from_(self.BUCKET).download(storage_path)
            if isinstance(payload, bytes):
                return payload
            if isinstance(payload, bytearray):
                return bytes(payload)
            raise TypeError("Storage n'a pas renvoyé un fichier binaire.")
        except Exception as exc:
            raise OriaCodeRuntimeSyncRepositoryError("Impossible de vérifier un fichier Oria Storage.") from exc

    def create_signed_download_url(self, storage_path: str, expires_in: int = 900) -> str:
        try:
            response = self.client.storage.from_(self.BUCKET).create_signed_url(storage_path, expires_in)
            data = self._dict(response)
            signed_url = data.get("signedURL") or data.get("signedUrl") or data.get("signed_url") or data.get("url")
            if not isinstance(signed_url, str) or not signed_url:
                raise ValueError("URL de téléchargement signée absente.")
            base = os.getenv("NEXT_PUBLIC_SUPABASE_URL", "").rstrip("/") + "/"
            return urljoin(base, signed_url)
        except Exception as exc:
            raise OriaCodeRuntimeSyncRepositoryError("Impossible de préparer la restauration depuis Oria Storage.") from exc

    def commit_checkpoint(
        self, *, device_id: str, user_id: str, project_id: str, request_id: str,
        expected_checkpoint_id: str | None, manifest: dict[str, Any],
        manifest_sha256: str, total_bytes: int, file_count: int,
    ) -> dict[str, Any]:
        params = {
            "p_device_id": self._uuid(device_id, "appareil"),
            "p_user_id": self._uuid(user_id, "utilisateur"),
            "p_project_id": self._uuid(project_id, "projet"),
            "p_request_id": self._uuid(request_id, "requête"),
            "p_expected_checkpoint_id": self._uuid(expected_checkpoint_id, "checkpoint") if expected_checkpoint_id else None,
            "p_manifest": manifest,
            "p_manifest_sha256": manifest_sha256,
            "p_total_bytes": int(total_bytes),
            "p_file_count": int(file_count),
        }
        data = self._execute_rpc(self.client.rpc(self.COMMIT_RPC, params), "commit checkpoint")
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict) or not data.get("id"):
            raise OriaCodeRuntimeSyncRepositoryError("La base n'a pas confirmé le checkpoint Runtime.")
        if str(data.get("user_id")) != params["p_user_id"] or str(data.get("project_id")) != params["p_project_id"]:
            raise OriaCodeRuntimeSyncRepositoryError("La base a retourné un checkpoint avec une propriété incohérente.")
        return data
