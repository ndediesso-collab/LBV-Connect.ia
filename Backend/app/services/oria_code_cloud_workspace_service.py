"""Owner-scoped file browsing over confirmed private Supabase Runtime checkpoints."""
from __future__ import annotations

import hashlib
import mimetypes
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from fastapi import HTTPException

from app.repositories.oria_code_workspace_repository import OriaCodeWorkspaceRepository
from app.repositories.oria_code_runtime_sync_repository import OriaCodeRuntimeSyncRepository
from app.services.oria_code_opencode_client import safe_relative_path, UnsafeWorkspacePathError
from app.services.oria_code_snapshot_service import OriaCodeSnapshotService


class OriaCodeCloudWorkspaceService:
    def __init__(self, *, project_repository: Any | None = None, sync_repository: Any | None = None,
                 max_text_bytes: int = 2 * 1024 * 1024, max_download_bytes: int = 25 * 1024 * 1024):
        self.project_repository = project_repository or OriaCodeWorkspaceRepository()
        self.sync_repository = sync_repository or OriaCodeRuntimeSyncRepository()
        self.max_text_bytes = max_text_bytes
        self.max_download_bytes = max_download_bytes

    @staticmethod
    def _uuid(value: str, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, f"Identifiant {label} invalide.") from exc

    def _owned_project(self, owner: str, project: str) -> dict[str, Any]:
        try:
            row = self.project_repository.get_project(owner, project)
        except Exception as exc:
            raise HTTPException(503, "Le projet Oria Code est temporairement indisponible.") from exc
        if not row:
            raise HTTPException(404, "Projet Oria Code introuvable.")
        if row.get("status") == "archived":
            raise HTTPException(409, "Ce projet est archivé.")
        return row

    def _latest(self, owner: str, project: str) -> dict[str, Any] | None:
        try:
            return self.sync_repository.get_latest_checkpoint(owner, project)
        except Exception as exc:
            raise HTTPException(503, "Le dernier checkpoint cloud est temporairement indisponible.") from exc

    @staticmethod
    def _manifest_files(checkpoint: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
        manifest = checkpoint.get("manifest") if isinstance(checkpoint, dict) else None
        files = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(files, dict):
            return {}
        return {str(path): item for path, item in files.items() if isinstance(item, dict)}

    @staticmethod
    def _excluded(path: str) -> bool:
        return OriaCodeSnapshotService._exclusion_category(path) is not None

    def checkpoint_info(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        row = self._latest(owner, project)
        if not row:
            return None
        return {
            "id": row.get("id"), "version_no": row.get("version_no"),
            "created_at": row.get("created_at"), "file_count": row.get("file_count"),
            "total_bytes": row.get("total_bytes"), "manifest_sha256": row.get("manifest_sha256"),
        }

    def list_files(self, user_id: str, project_id: str, directory: str = "") -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        try:
            relative_directory = safe_relative_path(directory, allow_empty=True)
        except UnsafeWorkspacePathError as exc:
            raise HTTPException(422, str(exc)) from exc
        checkpoint = self._latest(owner, project)
        manifest_files = self._manifest_files(checkpoint)
        prefix = f"{relative_directory}/" if relative_directory else ""
        entries: dict[str, dict[str, Any]] = {}
        for raw_path, metadata in manifest_files.items():
            try:
                path = safe_relative_path(raw_path)
            except UnsafeWorkspacePathError:
                continue
            if self._excluded(path) or not path.startswith(prefix):
                continue
            remainder = path[len(prefix):]
            if not remainder:
                continue
            first, separator, _rest = remainder.partition("/")
            child_path = f"{prefix}{first}"
            if separator:
                entries.setdefault(child_path, {"name": first, "path": child_path, "type": "directory", "size": None,
                                                 "modified_at": (checkpoint or {}).get("created_at")})
            else:
                entries[child_path] = {
                    "name": first, "path": child_path, "type": "file",
                    "size": metadata.get("size"),
                    "modified_at": metadata.get("modified_at") or (checkpoint or {}).get("created_at"),
                }
        return sorted(entries.values(), key=lambda item: (item["type"] != "directory", item["name"].lower(), item["path"]))

    def _read_cloud_object(self, owner: str, project: str, relative_path: str, *, limit: int) -> tuple[bytes, dict[str, Any]]:
        checkpoint = self._latest(owner, project)
        metadata = self._manifest_files(checkpoint).get(relative_path)
        if not isinstance(metadata, dict):
            raise HTTPException(404, "Ce fichier n'existe pas dans le dernier checkpoint confirmé.")
        storage_path = str(metadata.get("storage_path") or "")
        expected_prefix = f"{owner}/{project}/objects/"
        if not storage_path.startswith(expected_prefix):
            raise HTTPException(503, "Le manifeste cloud référence un objet hors du projet.")
        size = metadata.get("size")
        digest = str(metadata.get("sha256") or "").lower()
        if isinstance(size, bool) or not isinstance(size, int) or size < 0 or len(digest) != 64:
            raise HTTPException(503, "Les métadonnées du fichier sont invalides.")
        if size > limit:
            raise HTTPException(413, "Ce fichier dépasse la taille maximale autorisée.")
        try:
            content = self.sync_repository.download_object(storage_path)
        except Exception as exc:
            raise HTTPException(503, "Le fichier privé n'a pas pu être téléchargé depuis Oria Storage.") from exc
        if len(content) != size or hashlib.sha256(content).hexdigest() != digest:
            raise HTTPException(409, "L'intégrité du fichier cloud n'a pas pu être confirmée.")
        return content, metadata

    def read_text_file(self, user_id: str, project_id: str, relative_path: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        try:
            path = safe_relative_path(relative_path)
        except UnsafeWorkspacePathError as exc:
            raise HTTPException(422, str(exc)) from exc
        if self._excluded(path):
            raise HTTPException(403, "Ce fichier est exclu de l'accès Oria Code.")
        content, _metadata = self._read_cloud_object(owner, project, path, limit=self.max_text_bytes)
        if b"\x00" in content:
            raise HTTPException(415, "Ce fichier binaire ne peut pas être affiché dans l'éditeur texte.")
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(415, "Ce fichier n'est pas un texte UTF-8 affichable.") from exc
        return {"path": path, "content": decoded, "size": len(content), "encoding": "utf-8"}

    def download_file(self, user_id: str, project_id: str, relative_path: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        try:
            path = safe_relative_path(relative_path)
        except UnsafeWorkspacePathError as exc:
            raise HTTPException(422, str(exc)) from exc
        if self._excluded(path):
            raise HTTPException(403, "Ce fichier est exclu des téléchargements Oria Code.")
        content, metadata = self._read_cloud_object(owner, project, path, limit=self.max_download_bytes)
        filename = PurePosixPath(path).name
        media_type = str(metadata.get("content_type") or mimetypes.guess_type(filename)[0] or "application/octet-stream")
        return {"path": path, "filename": filename, "media_type": media_type, "content": content}
