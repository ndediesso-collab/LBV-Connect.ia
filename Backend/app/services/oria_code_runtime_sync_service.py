"""Incremental file manifests, hash verification and atomic Runtime checkpoints."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
from typing import Any
from uuid import UUID

from fastapi import HTTPException

from app.repositories.oria_code_runtime_sync_repository import (
    OriaCodeRuntimeSyncConflictError,
    OriaCodeRuntimeSyncRepository,
    OriaCodeRuntimeSyncRepositoryError,
)
from pathlib import Path, PurePosixPath


class UnsafeSyncPathError(ValueError):
    pass


def safe_relative_path(value: str) -> str:
    raw = str(value or "").replace("\\", "/")
    if not raw or "\x00" in raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise UnsafeSyncPathError("Un chemin relatif au projet est requis.")
    parts = raw.split("/")
    if any(part in {"", ".", ".."} or part.endswith((".", " ")) for part in parts):
        raise UnsafeSyncPathError("Le chemin relatif au projet est invalide.")
    return PurePosixPath(*parts).as_posix()


_SECRET_EXACT = {".env", ".netrc", ".pypirc", ".npmrc", "id_rsa", "id_ed25519", "credentials", "credentials.json", "service-account.json", "secrets.json", "secrets.yaml", "secrets.yml"}
_SECRET_SUFFIX = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}
_IGNORED = {".git", ".hg", ".svn", ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", "node_modules", "bower_components", "vendor", ".venv", "venv", "env", "__pycache__", ".next", ".nuxt", ".output", ".cache", ".turbo", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", "coverage", "dist", "build", "target", "out", ".remotion"}


def _secret_name(name: str) -> bool:
    lower = name.lower()
    if lower in _SECRET_EXACT or Path(lower).suffix in _SECRET_SUFFIX:
        return True
    if lower.startswith(".env.") and lower not in {".env.example", ".env.sample", ".env.template"}:
        return True
    return bool(re.search(r"(?i)(?:^|[-_.])(secret|token|private[-_]?key|credential)(?:[-_.]|$)", name))


def _excluded_path(path: str) -> bool:
    return path.startswith("__oria_code__/") or any(part.lower() in _IGNORED or _secret_name(part) for part in PurePosixPath(path).parts)

_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


class OriaCodeRuntimeSyncService:
    MAX_FILE_COUNT = 20_000
    MAX_FILE_BYTES = 100 * 1024 * 1024
    MAX_TOTAL_BYTES = 500 * 1024 * 1024

    def __init__(self, repository: Any | None = None):
        self.repository = repository or OriaCodeRuntimeSyncRepository()

    @staticmethod
    def _uuid(value: str, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, f"Identifiant {label} invalide.") from exc

    @staticmethod
    def _repo(call, *args, **kwargs):
        try:
            return call(*args, **kwargs)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OriaCodeRuntimeSyncConflictError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OriaCodeRuntimeSyncRepositoryError as exc:
            raise HTTPException(503, "La synchronisation Oria est temporairement indisponible.") from exc

    def _owned_project(self, owner: str, project: str) -> dict[str, Any]:
        row = self._repo(self.repository.get_project, owner, project)
        if row is None:
            raise HTTPException(404, "Projet introuvable.")
        if row.get("status") == "archived":
            raise HTTPException(409, "Ce projet est archivé et ne peut pas recevoir de synchronisation.")
        return row

    @staticmethod
    def _latest_files(checkpoint: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
        manifest = checkpoint.get("manifest") if checkpoint else None
        files = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(files, dict):
            return {}
        return {str(path): item for path, item in files.items() if isinstance(item, dict)}

    def _normalize_files(self, files: Any) -> tuple[list[dict[str, Any]], int]:
        if not isinstance(files, list) or len(files) > self.MAX_FILE_COUNT:
            raise HTTPException(413, "Le manifeste contient trop de fichiers.")
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        total_bytes = 0
        for item in files:
            if not isinstance(item, dict):
                raise HTTPException(422, "Une entrée du manifeste est invalide.")
            try:
                path = safe_relative_path(str(item.get("path") or ""))
            except UnsafeSyncPathError as exc:
                raise HTTPException(422, str(exc)) from exc
            if _excluded_path(path):
                raise HTTPException(403, "Le manifeste contient un fichier exclu (secret, dépendance ou métadonnée interne).")
            if path in seen:
                raise HTTPException(422, "Le manifeste contient un chemin en double.")
            seen.add(path)
            digest = str(item.get("sha256") or "").lower()
            size = item.get("size")
            if not _SHA256_RE.fullmatch(digest):
                raise HTTPException(422, "Une empreinte SHA-256 du manifeste est invalide.")
            if isinstance(size, bool) or not isinstance(size, int) or size < 0 or size > self.MAX_FILE_BYTES:
                raise HTTPException(413, "La taille d'un fichier du manifeste est invalide ou dépasse 100 Mo.")
            content_type = str(item.get("content_type") or mimetypes.guess_type(path)[0] or "application/octet-stream")[:128]
            if not re.fullmatch(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+", content_type):
                content_type = "application/octet-stream"
            total_bytes += size
            if total_bytes > self.MAX_TOTAL_BYTES:
                raise HTTPException(413, "Le projet dépasse la limite de 500 Mo par checkpoint Runtime.")
            normalized.append({"path": path, "size": size, "sha256": digest, "content_type": content_type})
        normalized.sort(key=lambda entry: entry["path"])
        return normalized, total_bytes

    def latest_checkpoint(self, device: dict[str, Any], project_id: str) -> dict[str, Any]:
        owner = self._uuid(str(device.get("user_id") or ""), "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        row = self._repo(self.repository.get_latest_checkpoint, owner, project)
        if row is None:
            return {"checkpoint": None, "manifest": {"format": 1, "project_id": project, "files": {}}}
        return {
            "checkpoint": self._public_checkpoint(row),
            "manifest": row.get("manifest") if isinstance(row.get("manifest"), dict) else {"format": 1, "project_id": project, "files": {}},
        }

    @staticmethod
    def _public_checkpoint(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row.get("id"),
            "version_no": row.get("version_no"),
            "manifest_sha256": row.get("manifest_sha256"),
            "total_bytes": row.get("total_bytes"),
            "file_count": row.get("file_count"),
            "created_at": row.get("created_at"),
        }

    def prepare_sync(self, device: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        owner = self._uuid(str(device.get("user_id") or ""), "utilisateur")
        device_id = self._uuid(str(device.get("id") or ""), "appareil")
        project = self._uuid(str(payload.get("project_id") or ""), "projet")
        request_id = self._uuid(str(payload.get("request_id") or ""), "requête")
        self._owned_project(owner, project)
        files, total_bytes = self._normalize_files(payload.get("files"))
        latest = self._repo(self.repository.get_latest_checkpoint, owner, project)
        latest_id = str(latest.get("id")) if latest else None
        expected = payload.get("base_checkpoint_id")
        expected = str(expected) if expected else None
        if expected != latest_id:
            raise HTTPException(409, "Le checkpoint cloud a changé. Recharge le manifeste avant de synchroniser.")
        latest_files = self._latest_files(latest)
        existing_by_hash: dict[tuple[str, int], str] = {}
        for old in latest_files.values():
            if old.get("sha256") and old.get("storage_path"):
                try:
                    existing_by_hash[(str(old["sha256"]), int(old.get("size") or 0))] = str(old["storage_path"])
                except (TypeError, ValueError):
                    continue
        uploads: list[dict[str, Any]] = []
        requested_hashes: set[str] = set()
        for entry in files:
            old = latest_files.get(entry["path"])
            if old and old.get("sha256") == entry["sha256"] and int(old.get("size") or 0) == entry["size"]:
                continue
            if (entry["sha256"], entry["size"]) in existing_by_hash:
                continue
            if entry["sha256"] in requested_hashes:
                continue
            requested_hashes.add(entry["sha256"])
            storage_path = f"{owner}/{project}/objects/{entry['sha256']}/{request_id}"
            upload_url = self._repo(self.repository.create_signed_upload_url, storage_path)
            uploads.append({
                "sha256": entry["sha256"], "size": entry["size"],
                "storage_path": storage_path, "upload_url": upload_url,
            })
        return {
            "project_id": project,
            "device_id": device_id,
            "base_checkpoint_id": latest_id,
            "file_count": len(files),
            "total_bytes": total_bytes,
            "uploads": uploads,
        }

    def commit_sync(self, device: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        owner = self._uuid(str(device.get("user_id") or ""), "utilisateur")
        device_id = self._uuid(str(device.get("id") or ""), "appareil")
        project = self._uuid(str(payload.get("project_id") or ""), "projet")
        request_id = self._uuid(str(payload.get("request_id") or ""), "requête")
        self._owned_project(owner, project)
        files, total_bytes = self._normalize_files(payload.get("files"))
        # Reconcile a lost HTTP response before checking the current base cursor.
        # The same request_id must never create a second checkpoint.
        existing_request = self._repo(self.repository.get_checkpoint_by_request, device_id, request_id)
        if existing_request:
            existing_manifest = existing_request.get("manifest") if isinstance(existing_request.get("manifest"), dict) else {}
            existing_files = existing_manifest.get("files") if isinstance(existing_manifest.get("files"), dict) else {}
            same_content = len(existing_files) == len(files) and all(
                isinstance(existing_files.get(entry["path"]), dict)
                and existing_files[entry["path"]].get("sha256") == entry["sha256"]
                and int(existing_files[entry["path"]].get("size") or 0) == entry["size"]
                for entry in files
            )
            if str(existing_request.get("project_id")) != project or not same_content:
                raise HTTPException(409, "Cette requête de checkpoint a déjà été utilisée avec un autre contenu.")
            latest_after_replay = self._repo(self.repository.get_latest_checkpoint, owner, project)
            if not latest_after_replay or str(latest_after_replay.get("id")) != str(existing_request.get("id")):
                raise HTTPException(409, "Un autre appareil a créé une version plus récente ; la synchronisation doit être réconciliée.")
            return {"checkpoint": self._public_checkpoint(existing_request), "manifest_sha256": existing_request.get("manifest_sha256"), "confirmed": True, "duplicate": True}
        latest = self._repo(self.repository.get_latest_checkpoint, owner, project)
        latest_id = str(latest.get("id")) if latest else None
        expected = payload.get("base_checkpoint_id")
        expected = str(expected) if expected else None
        if expected != latest_id:
            raise HTTPException(409, "Un autre appareil a modifié le projet. Le checkpoint local reste en attente de réconciliation.")
        latest_files = self._latest_files(latest)
        known_objects: dict[tuple[str, int], str] = {}
        for old in latest_files.values():
            try:
                known_objects[(str(old.get("sha256")), int(old.get("size") or 0))] = str(old.get("storage_path"))
            except (TypeError, ValueError):
                continue
        manifest_files: dict[str, dict[str, Any]] = {}
        verified_hashes: set[tuple[str, int]] = set()
        for entry in files:
            old = latest_files.get(entry["path"])
            key = (entry["sha256"], entry["size"])
            if old and old.get("sha256") == entry["sha256"] and int(old.get("size") or 0) == entry["size"]:
                storage_path = str(old.get("storage_path"))
            elif key in known_objects:
                storage_path = known_objects[key]
            else:
                storage_path = f"{owner}/{project}/objects/{entry['sha256']}/{request_id}"
            expected_legacy_path = f"{owner}/{project}/objects/{entry['sha256']}"
            expected_immutable_prefix = expected_legacy_path + "/"
            immutable_suffix = storage_path[len(expected_immutable_prefix):] if storage_path.startswith(expected_immutable_prefix) else ""
            try:
                valid_immutable_suffix = str(UUID(immutable_suffix)) == immutable_suffix
            except (ValueError, TypeError, AttributeError):
                valid_immutable_suffix = False
            # Legacy content-addressed objects remain readable. New objects get
            # an immutable per-checkpoint suffix so a file reintroduced after
            # deletion never collides with an older retained Storage object.
            if storage_path != expected_legacy_path and not valid_immutable_suffix:
                raise HTTPException(503, "Le manifeste cloud référence un objet de stockage incohérent.")
            if key not in verified_hashes and key not in known_objects:
                content = self._repo(self.repository.download_object, storage_path)
                if len(content) != entry["size"] or hashlib.sha256(content).hexdigest() != entry["sha256"]:
                    raise HTTPException(409, "Un fichier reçu dans Storage ne correspond pas à son empreinte SHA-256.")
                verified_hashes.add(key)
            manifest_files[entry["path"]] = {
                "size": entry["size"],
                "sha256": entry["sha256"],
                "storage_path": storage_path,
                "content_type": entry["content_type"],
            }
        removed_paths = sorted(set(latest_files) - set(manifest_files))
        manifest = {
            "format": 1,
            "project_id": project,
            "files": manifest_files,
            # The manifest is a full-state snapshot; tombstones explain deletions
            # relative to its immediate predecessor for audit/reconciliation.
            "tombstones": removed_paths,
        }
        canonical = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()
        row = self._repo(
            self.repository.commit_checkpoint,
            device_id=device_id,
            user_id=owner,
            project_id=project,
            request_id=request_id,
            expected_checkpoint_id=expected,
            manifest=manifest,
            manifest_sha256=digest,
            total_bytes=total_bytes,
            file_count=len(files),
        )
        return {"checkpoint": self._public_checkpoint(row), "manifest_sha256": digest, "confirmed": True}

    def prepare_restore(self, device: dict[str, Any], project_id: str) -> dict[str, Any]:
        owner = self._uuid(str(device.get("user_id") or ""), "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        latest = self._repo(self.repository.get_latest_checkpoint, owner, project)
        if latest is None:
            raise HTTPException(404, "Aucun checkpoint cloud n'existe pour ce projet.")
        manifest = latest.get("manifest") if isinstance(latest.get("manifest"), dict) else {}
        files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
        if len(files) > self.MAX_FILE_COUNT:
            raise HTTPException(503, "Le manifeste cloud dépasse la limite de fichiers autorisée.")
        downloads: list[dict[str, Any]] = []
        total_bytes = 0
        for relative_path, entry in sorted(files.items()):
            if not isinstance(entry, dict):
                raise HTTPException(503, "Le manifeste cloud du projet est invalide.")
            try:
                path = safe_relative_path(str(relative_path))
            except UnsafeSyncPathError as exc:
                raise HTTPException(503, "Le manifeste cloud contient un chemin invalide.") from exc
            if _excluded_path(path):
                raise HTTPException(503, "Le manifeste cloud contient un fichier exclu.")
            storage_path = str(entry.get("storage_path") or "")
            if not storage_path.startswith(f"{owner}/{project}/objects/"):
                raise HTTPException(503, "Le manifeste cloud référence un objet hors du projet.")
            digest = str(entry.get("sha256") or "").lower()
            size = entry.get("size")
            if not _SHA256_RE.fullmatch(digest) or isinstance(size, bool) or not isinstance(size, int) or size < 0 or size > self.MAX_FILE_BYTES:
                raise HTTPException(503, "Le manifeste cloud contient des métadonnées de fichier invalides.")
            legacy_path = f"{owner}/{project}/objects/{digest}"
            immutable_prefix = legacy_path + "/"
            immutable_suffix = storage_path[len(immutable_prefix):] if storage_path.startswith(immutable_prefix) else ""
            try:
                valid_immutable_suffix = str(UUID(immutable_suffix)) == immutable_suffix
            except (ValueError, TypeError, AttributeError):
                valid_immutable_suffix = False
            if storage_path != legacy_path and not valid_immutable_suffix:
                raise HTTPException(503, "Le manifeste cloud référence un objet de stockage incohérent.")
            total_bytes += size
            if total_bytes > self.MAX_TOTAL_BYTES:
                raise HTTPException(503, "Le manifeste cloud dépasse la limite de taille autorisée.")
            url = self._repo(self.repository.create_signed_download_url, storage_path, 900)
            downloads.append({
                "path": path,
                "size": int(entry.get("size") or 0),
                "sha256": str(entry.get("sha256") or ""),
                "content_type": str(entry.get("content_type") or "application/octet-stream"),
                "download_url": url,
            })
        return {"checkpoint": self._public_checkpoint(latest), "files": downloads}
