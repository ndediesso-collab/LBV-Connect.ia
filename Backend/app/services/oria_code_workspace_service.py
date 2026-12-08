"""Owner-scoped OpenCode session and project-file browsing for ORIA Code."""
from __future__ import annotations

import mimetypes
import os
import re
from pathlib import Path
from pathlib import PurePosixPath
from typing import Any, Callable
from urllib.parse import quote
from uuid import UUID

from fastapi import HTTPException

from app.repositories.oria_code_workspace_repository import (
    OriaCodeWorkspaceRepository,
    OriaCodeWorkspaceRepositoryError,
)
from app.services.oria_code_opencode_client import (
    OpenCodeAdapterError,
    OpenCodeNotConfiguredError,
    OpenCodeRequestError,
    OriaCodeOpenCodeClient,
    UnsafeWorkspacePathError,
    safe_relative_path,
)
from app.services.oria_code_snapshot_service import OriaCodeSnapshotService

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,128}$")


class OriaCodeWorkspaceService:
    def __init__(
        self,
        repository: OriaCodeWorkspaceRepository | None = None,
        *,
        client_factory: Callable[[], Any] | None = None,
        snapshot_service: OriaCodeSnapshotService | None = None,
        max_text_bytes: int | None = None,
        max_download_bytes: int | None = None,
    ) -> None:
        self.repository = repository or OriaCodeWorkspaceRepository()
        self.client_factory = client_factory or OriaCodeOpenCodeClient
        self.snapshot_service = snapshot_service or OriaCodeSnapshotService()
        self.max_text_bytes = max_text_bytes or int(os.getenv("ORIA_CODE_MAX_TEXT_PREVIEW_BYTES", str(2 * 1024 * 1024)))
        self.max_download_bytes = max_download_bytes or int(os.getenv("ORIA_CODE_MAX_FILE_DOWNLOAD_BYTES", str(25 * 1024 * 1024)))

    @staticmethod
    def _uuid(value: str, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, f"Identifiant {label} invalide.") from exc

    def _project(self, owner: str, project: str) -> dict[str, Any]:
        try:
            row = self.repository.get_project(owner, project)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OriaCodeWorkspaceRepositoryError as exc:
            raise HTTPException(503, "Le service ORIA Code est temporairement indisponible.") from exc
        if row is None:
            raise HTTPException(404, "Projet introuvable.")
        if row.get("status") == "archived":
            raise HTTPException(409, "Ce projet est archivé. Restaurez-le avant cette opération.")
        return row

    @staticmethod
    def _client_error(exc: Exception) -> HTTPException:
        if isinstance(exc, UnsafeWorkspacePathError):
            return HTTPException(422, str(exc))
        if isinstance(exc, OpenCodeNotConfiguredError):
            return HTTPException(503, str(exc))
        if isinstance(exc, OpenCodeRequestError):
            return HTTPException(502, "L'environnement OpenCode n'a pas pu traiter la demande.")
        if isinstance(exc, OpenCodeAdapterError):
            return HTTPException(503, "L'environnement OpenCode est temporairement indisponible.")
        return HTTPException(503, "L'environnement OpenCode est temporairement indisponible.")

    def connect_session(self, user_id: str, project_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        row = self._project(owner, project)
        restored_latest = self._restore_latest_if_workspace_missing(owner, project)
        try:
            client = self.client_factory()
        except Exception as exc:
            raise self._client_error(exc) from exc
        try:
            previous_id = row.get("opencode_session_id")
            if previous_id and _SESSION_ID_RE.fullmatch(str(previous_id)):
                try:
                    session = client.get_session(owner, project, str(previous_id))
                    payload = self._session_payload(session, reused=True)
                    payload["restored_latest_snapshot"] = restored_latest
                    return payload
                except OpenCodeRequestError as exc:
                    if exc.status_code not in {404, 410}:
                        raise
                    # The server-side session no longer exists. Recreate only
                    # the idle session; never submit a prompt or invoke its LLM.
            session = client.create_session(owner, project, title=str(row.get("name") or "Oria Code"))
            session_id = session.get("id") if isinstance(session, dict) else None
            if not isinstance(session_id, str) or not _SESSION_ID_RE.fullmatch(session_id):
                raise OpenCodeRequestError("OpenCode n'a pas retourné un identifiant de session valide.")
            try:
                saved = self.repository.save_session(owner, project, session_id)
            except OriaCodeWorkspaceRepositoryError as exc:
                raise HTTPException(503, "La session a été créée, mais son rattachement au projet n'a pas pu être enregistré.") from exc
            if saved is None:
                raise HTTPException(404, "Projet introuvable lors de l'enregistrement de la session.")
            payload = self._session_payload(session, reused=False)
            payload["restored_latest_snapshot"] = restored_latest
            return payload
        except HTTPException:
            raise
        except Exception as exc:
            raise self._client_error(exc) from exc
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    def _restore_latest_if_workspace_missing(self, owner: str, project: str) -> bool:
        """Recover the latest confirmed snapshot when the runtime workspace vanished.

        An existing non-empty workspace is never overwritten implicitly. A
        symlink or non-directory at an assigned workspace path fails closed.
        """
        versions = self.snapshot_service.list_versions(owner, project)
        if not versions:
            return False
        resolver = self.snapshot_service._resolver()
        root = Path(resolver.root).resolve(strict=True)
        owner_directory = root / owner
        workspace = owner_directory / project
        if owner_directory.is_symlink() or workspace.is_symlink():
            raise HTTPException(409, "Le workspace contient un lien symbolique interdit.")
        if not owner_directory.exists():
            needs_restore = True
        elif not owner_directory.is_dir():
            raise HTTPException(409, "Le dossier propriétaire du workspace est invalide.")
        elif not workspace.exists():
            needs_restore = True
        elif not workspace.is_dir():
            raise HTTPException(409, "Le workspace du projet n'est pas un dossier.")
        else:
            resolved = workspace.resolve(strict=True)
            if not resolved.is_relative_to(root):
                raise HTTPException(409, "Le workspace sort du répertoire autorisé.")
            try:
                needs_restore = not any(workspace.iterdir())
            except OSError as exc:
                raise HTTPException(409, "Le workspace du projet est inaccessible.") from exc
        if not needs_restore:
            return False
        latest = versions[0]
        version_id = latest.get("id")
        if not version_id:
            raise HTTPException(503, "La dernière version du projet est invalide.")
        self.snapshot_service.restore_version(owner, project, str(version_id))
        return True

    @staticmethod
    def _session_payload(session: dict[str, Any], *, reused: bool) -> dict[str, Any]:
        return {
            "session_id": session.get("id"),
            "title": str(session.get("title") or "Oria Code")[:120],
            "reused": reused,
            "agent_invoked": False,
        }

    @staticmethod
    def _excluded(path: str) -> bool:
        return OriaCodeSnapshotService._exclusion_category(path) is not None

    def list_files(self, user_id: str, project_id: str, directory: str = "") -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._project(owner, project)
        self._restore_latest_if_workspace_missing(owner, project)
        try:
            relative_directory = safe_relative_path(directory, allow_empty=True)
            client = self.client_factory()
            try:
                raw_entries = client.list_files(owner, project, relative_directory=relative_directory)
            finally:
                close = getattr(client, "close", None)
                if callable(close):
                    close()
        except Exception as exc:
            raise self._client_error(exc) from exc

        result: list[dict[str, Any]] = []
        for entry in raw_entries:
            raw_path = entry.get("path") if isinstance(entry, dict) else None
            if not isinstance(raw_path, str):
                continue
            try:
                path = safe_relative_path(raw_path)
            except UnsafeWorkspacePathError:
                continue
            if self._excluded(path):
                continue
            raw_type = str(entry.get("type") or "file").lower()
            entry_type = "directory" if raw_type in {"directory", "dir", "folder"} else "file"
            name = PurePosixPath(path).name
            result.append({
                "name": name,
                "path": path,
                "type": entry_type,
                "size": self._safe_size(entry.get("size", entry.get("size_bytes"))),
                "modified_at": entry.get("modified_at") or entry.get("mtime") or None,
            })
        result.sort(key=lambda item: (item["type"] != "directory", item["name"].lower(), item["path"]))
        return result

    @staticmethod
    def _safe_size(value: Any) -> int | None:
        try:
            size = int(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return size if 0 <= size <= 10**12 else None

    def read_text_file(self, user_id: str, project_id: str, relative_path: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._project(owner, project)
        self._restore_latest_if_workspace_missing(owner, project)
        try:
            path = safe_relative_path(relative_path)
        except UnsafeWorkspacePathError as exc:
            raise HTTPException(422, str(exc)) from exc
        if self._excluded(path):
            raise HTTPException(403, "Ce fichier est exclu de l'accès Oria Code.")
        try:
            client = self.client_factory()
            try:
                content = client.read_file(owner, project, path)
            finally:
                close = getattr(client, "close", None)
                if callable(close):
                    close()
        except Exception as exc:
            raise self._client_error(exc) from exc
        if len(content) > self.max_text_bytes:
            raise HTTPException(413, "Ce fichier est trop volumineux pour l'aperçu texte.")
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
        self._project(owner, project)
        self._restore_latest_if_workspace_missing(owner, project)
        try:
            path = safe_relative_path(relative_path)
        except UnsafeWorkspacePathError as exc:
            raise HTTPException(422, str(exc)) from exc
        if self._excluded(path):
            raise HTTPException(403, "Ce fichier est exclu des téléchargements Oria Code.")
        try:
            client = self.client_factory()
            try:
                content = client.read_file(owner, project, path)
            finally:
                close = getattr(client, "close", None)
                if callable(close):
                    close()
        except Exception as exc:
            raise self._client_error(exc) from exc
        if len(content) > self.max_download_bytes:
            raise HTTPException(413, "Ce fichier dépasse la taille maximale de téléchargement.")
        filename = PurePosixPath(path).name
        media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        return {"path": path, "filename": filename, "media_type": media_type, "content": content}
