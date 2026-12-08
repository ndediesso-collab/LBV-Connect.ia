"""Owner-scoped Supabase persistence for ORIA Code snapshots."""
from __future__ import annotations

from typing import Any
from uuid import UUID


class OriaCodeSnapshotRepositoryError(RuntimeError):
    """A safe, non-sensitive persistence error."""


class OriaCodeSnapshotRepository:
    BUCKET = "oria-code"
    PROJECTS = "oria_code_projects"
    VERSIONS = "oria_code_versions"
    COMMIT_RPC = "oria_code_commit_version"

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
            raise ValueError(f"{label} doit être un UUID valide.") from exc

    @staticmethod
    def _data(response: Any) -> Any:
        return response.get("data") if isinstance(response, dict) else getattr(response, "data", None)

    @classmethod
    def _rows(cls, response: Any) -> list[dict[str, Any]]:
        data = cls._data(response)
        if isinstance(data, dict):
            return [data]
        if isinstance(data, (list, tuple)):
            return [item for item in data if isinstance(item, dict)]
        return []

    @classmethod
    def _execute(cls, query: Any, operation: str) -> list[dict[str, Any]]:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                raise OriaCodeSnapshotRepositoryError(f"Supabase a refusé l'opération {operation}.")
            return cls._rows(response)
        except OriaCodeSnapshotRepositoryError:
            raise
        except Exception as exc:
            raise OriaCodeSnapshotRepositoryError(f"Échec de persistance ORIA Code ({operation}).") from exc

    @classmethod
    def _execute_raw(cls, query: Any, operation: str) -> Any:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                raise OriaCodeSnapshotRepositoryError(f"Supabase a refusé l'opération {operation}.")
            return cls._data(response)
        except OriaCodeSnapshotRepositoryError:
            raise
        except Exception as exc:
            raise OriaCodeSnapshotRepositoryError(f"Échec de persistance ORIA Code ({operation}).") from exc

    def get_project(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        query = (self.client.table(self.PROJECTS).select("*")
                 .eq("id", project).eq("user_id", owner).limit(1))
        rows = self._execute(query, "get_snapshot_project")
        return rows[0] if rows else None

    def list_versions(self, user_id: str, project_id: str) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        query = (self.client.table(self.VERSIONS).select("*")
                 .eq("user_id", owner).eq("project_id", project)
                 .order("version_no", desc=True))
        return self._execute(query, "list_versions")

    def get_version(self, user_id: str, project_id: str, version_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        version = self._uuid(version_id, "version_id")
        query = (self.client.table(self.VERSIONS).select("*")
                 .eq("id", version).eq("project_id", project).eq("user_id", owner).limit(1))
        rows = self._execute(query, "get_version")
        return rows[0] if rows else None

    def find_version_by_storage_path(
        self, user_id: str, project_id: str, storage_path: str
    ) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        query = (self.client.table(self.VERSIONS).select("*")
                 .eq("user_id", owner).eq("project_id", project)
                 .eq("storage_bucket", self.BUCKET).eq("storage_path", storage_path).limit(1))
        rows = self._execute(query, "reconcile_uploaded_snapshot")
        return rows[0] if rows else None

    def commit_version(
        self,
        *,
        user_id: str,
        project_id: str,
        storage_path: str,
        archive_size: int,
        sha256: str,
        manifest: dict[str, Any],
        reason: str,
        comment: str | None,
    ) -> dict[str, Any]:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        params = {
            "p_user_id": owner,
            "p_project_id": project,
            "p_storage_bucket": self.BUCKET,
            "p_storage_path": storage_path,
            "p_archive_size": int(archive_size),
            "p_sha256": sha256,
            "p_manifest": manifest,
            "p_reason": reason,
            "p_comment": comment,
        }
        data = self._execute_raw(self.client.rpc(self.COMMIT_RPC, params), "commit_version")
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict) or not data.get("id"):
            raise OriaCodeSnapshotRepositoryError("La base n'a pas confirmé la création de la version.")
        if str(data.get("user_id")) != owner or str(data.get("project_id")) != project:
            raise OriaCodeSnapshotRepositoryError("La base a retourné une version avec une propriété incohérente.")
        return data

    def upload_archive(self, storage_path: str, content: bytes) -> None:
        try:
            self.client.storage.from_(self.BUCKET).upload(
                path=storage_path,
                file=content,
                file_options={
                    "content-type": "application/zip",
                    "cache-control": "3600",
                    "upsert": "false",
                },
            )
        except Exception as exc:
            raise OriaCodeSnapshotRepositoryError("Impossible d'enregistrer l'archive dans Supabase Storage.") from exc

    def download_archive(self, storage_path: str) -> bytes:
        try:
            payload = self.client.storage.from_(self.BUCKET).download(storage_path)
            if isinstance(payload, bytes):
                return payload
            if isinstance(payload, bytearray):
                return bytes(payload)
            raise TypeError("Storage n'a pas retourné de données binaires.")
        except Exception as exc:
            raise OriaCodeSnapshotRepositoryError("Impossible de récupérer l'archive depuis Supabase Storage.") from exc

    def remove_archive(self, storage_path: str) -> None:
        try:
            self.client.storage.from_(self.BUCKET).remove([storage_path])
        except Exception as exc:
            # Cleanup is best-effort. The immutable path and reconciliation query
            # keep an orphan detectable for a later maintenance task.
            raise OriaCodeSnapshotRepositoryError("Impossible de supprimer une archive temporaire.") from exc

    def create_download_url(self, storage_path: str, expires_in: int) -> str:
        try:
            response = self.client.storage.from_(self.BUCKET).create_signed_url(
                storage_path, expires_in, {"download": True}
            )
            data = response.get("data") if isinstance(response, dict) else getattr(response, "data", None)
            if data is None and isinstance(response, dict):
                data = response
            if isinstance(data, dict):
                url = data.get("signedURL") or data.get("signedUrl") or data.get("signed_url")
            else:
                url = getattr(data, "signed_url", None) or getattr(data, "signedURL", None)
            if not isinstance(url, str) or not url.startswith(("https://", "http://")):
                raise ValueError("URL signée absente.")
            return url
        except Exception as exc:
            raise OriaCodeSnapshotRepositoryError("Impossible de générer le lien temporaire de téléchargement.") from exc
