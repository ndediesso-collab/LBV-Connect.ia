"""Snapshot creation, integrity checks and atomic workspace restoration for ORIA Code."""
from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import stat
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.repositories.oria_code_snapshot_repository import (
    OriaCodeSnapshotRepository,
    OriaCodeSnapshotRepositoryError,
)

MANIFEST_ENTRY = "__oria_code__/snapshot-manifest.json"
IGNORED_DIRECTORIES = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "vendor",
    ".venv", "venv", "env", "__pycache__", ".next", ".nuxt", ".output",
    ".cache", ".turbo", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".tox", "coverage", "dist", "build", "target", "out", ".remotion",
}
SECRET_EXACT_NAMES = {
    ".env", ".netrc", ".pypirc", ".npmrc", "id_rsa", "id_ed25519",
    "credentials", "credentials.json", "service-account.json",
    "firebase-adminsdk.json", "secrets.json", "secrets.yaml", "secrets.yml",
}
SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}
SECRET_NAME_RE = re.compile(r"(?i)(?:^|[-_.])(secret|token|private[-_]?key|credential)(?:[-_.]|$)")
ALLOWED_REASONS = {"task_completed", "checkpoint", "before_restore", "manual"}


class OriaCodeSnapshotError(RuntimeError):
    pass


class OriaCodeSnapshotService:
    def __init__(
        self,
        repository: OriaCodeSnapshotRepository | None = None,
        *,
        workspace_resolver: Any | None = None,
        max_archive_bytes: int | None = None,
        max_project_bytes: int | None = None,
        max_file_count: int | None = None,
        max_restore_bytes: int | None = None,
    ):
        self.repository = repository or OriaCodeSnapshotRepository()
        self._workspace_resolver = workspace_resolver
        self.max_archive_bytes = max_archive_bytes or int(os.getenv("ORIA_CODE_MAX_SNAPSHOT_BYTES", str(100 * 1024 * 1024)))
        self.max_project_bytes = max_project_bytes or int(os.getenv("ORIA_CODE_MAX_PROJECT_BYTES", str(500 * 1024 * 1024)))
        self.max_file_count = max_file_count or int(os.getenv("ORIA_CODE_MAX_SNAPSHOT_FILES", "20000"))
        self.max_restore_bytes = max_restore_bytes or int(os.getenv("ORIA_CODE_MAX_RESTORE_BYTES", str(500 * 1024 * 1024)))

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
        except OriaCodeSnapshotRepositoryError as exc:
            raise HTTPException(503, "Le stockage ORIA Code est temporairement indisponible.") from exc
        except Exception as exc:
            raise HTTPException(503, "Le stockage ORIA Code est temporairement indisponible.") from exc

    def _resolver(self):
        if self._workspace_resolver is not None:
            return self._workspace_resolver
        root = os.getenv("ORIA_CODE_WORKSPACE_ROOT", "").strip()
        if not root:
            raise HTTPException(503, "ORIA_CODE_WORKSPACE_ROOT n'est pas configuré côté serveur.")
        try:
            from app.services.oria_code_opencode_client import OriaCodeWorkspaceResolver
            self._workspace_resolver = OriaCodeWorkspaceResolver(root)
        except Exception as exc:
            raise HTTPException(503, "Le répertoire des workspaces ORIA Code n'est pas disponible.") from exc
        return self._workspace_resolver

    def _workspace(self, owner: str, project: str, *, create: bool = False) -> Path:
        try:
            workspace = self._resolver().resolve(owner, project, create=create)
            directory = Path(workspace.directory).resolve(strict=True)
            root = Path(self._resolver().root).resolve(strict=True)
            if not directory.is_dir() or not directory.is_relative_to(root):
                raise ValueError("Workspace hors du répertoire autorisé.")
            return directory
        except HTTPException:
            raise
        except Exception as exc:
            if create:
                raise HTTPException(503, "Impossible de préparer le workspace de restauration.") from exc
            raise HTTPException(409, "Le workspace du projet n'existe pas. Créez ou restaurez d'abord le workspace.") from exc

    def _owned_project(self, owner: str, project: str) -> dict[str, Any]:
        row = self._repo(self.repository.get_project, owner, project)
        if row is None:
            raise HTTPException(404, "Projet introuvable.")
        if row.get("status") == "archived":
            raise HTTPException(409, "Ce projet est archivé. Restaurez-le avant cette opération.")
        return row

    @staticmethod
    def _is_secret_name(name: str) -> bool:
        lower = name.lower()
        if lower in SECRET_EXACT_NAMES:
            return True
        if lower.startswith(".env.") and lower not in {".env.example", ".env.sample", ".env.template"}:
            return True
        if Path(lower).suffix in SECRET_SUFFIXES:
            return True
        if SECRET_NAME_RE.search(name):
            return True
        return False

    @classmethod
    def _exclusion_category(cls, relative: str, *, is_directory: bool = False) -> str | None:
        parts = PurePosixPath(relative).parts
        if any(part.lower() in IGNORED_DIRECTORIES for part in parts):
            return "cache_or_dependency"
        if any(cls._is_secret_name(part) for part in parts):
            return "secret"
        if relative == MANIFEST_ENTRY or relative.startswith("__oria_code__/"):
            return "reserved_metadata"
        return None

    @staticmethod
    def _is_linklike(path: Path) -> bool:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())

    @staticmethod
    def _hash_file(path: Path) -> tuple[int, str]:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        return size, digest.hexdigest()

    def _scan_workspace(self, workspace: Path) -> tuple[list[dict[str, Any]], dict[str, int], int]:
        entries: list[dict[str, Any]] = []
        excluded: dict[str, int] = {"secret": 0, "cache_or_dependency": 0, "symlink": 0, "reserved_metadata": 0}
        total_size = 0
        for root_text, directories, filenames in os.walk(workspace, topdown=True, followlinks=False):
            root = Path(root_text)
            try:
                resolved_root = root.resolve(strict=True)
            except OSError:
                raise HTTPException(409, "Un dossier du workspace est inaccessible pendant la sauvegarde.")
            if not resolved_root.is_relative_to(workspace):
                raise HTTPException(409, "Un chemin du workspace sort du dossier autorisé.")

            keep_directories: list[str] = []
            for directory_name in sorted(directories):
                directory_path = root / directory_name
                relative = directory_path.relative_to(workspace).as_posix()
                if self._is_linklike(directory_path):
                    excluded["symlink"] += 1
                    continue
                category = self._exclusion_category(relative, is_directory=True)
                if category:
                    excluded[category] += 1
                    continue
                keep_directories.append(directory_name)
            directories[:] = keep_directories

            for filename in sorted(filenames):
                path = root / filename
                relative = path.relative_to(workspace).as_posix()
                if self._is_linklike(path):
                    excluded["symlink"] += 1
                    continue
                category = self._exclusion_category(relative)
                if category:
                    excluded[category] += 1
                    continue
                try:
                    resolved = path.resolve(strict=True)
                    if not resolved.is_relative_to(workspace) or not resolved.is_file():
                        excluded["symlink"] += 1
                        continue
                    size, digest = self._hash_file(resolved)
                except OSError as exc:
                    raise HTTPException(409, "Un fichier du workspace est inaccessible pendant la sauvegarde.") from exc
                total_size += size
                if total_size > self.max_project_bytes:
                    raise HTTPException(413, "Le projet dépasse la taille maximale autorisée pour un snapshot.")
                entries.append({
                    "path": relative,
                    "type": "file",
                    "size": size,
                    "sha256": digest,
                    "mime_type": mimetypes.guess_type(filename)[0] or "application/octet-stream",
                })
                if len(entries) > self.max_file_count:
                    raise HTTPException(413, "Le projet contient trop de fichiers pour un snapshot.")
        entries.sort(key=lambda item: item["path"])
        return entries, excluded, total_size

    def _build_archive(self, owner: str, project: str, workspace: Path, reason: str) -> tuple[bytes, dict[str, Any], str]:
        entries, excluded, _total = self._scan_workspace(workspace)
        created_at = datetime.now(timezone.utc).isoformat()
        manifest: dict[str, Any] = {
            "manifest_version": 1,
            "project_id": project,
            "created_at": created_at,
            "reason": reason,
            "files": entries,
            "excluded": excluded,
        }
        output = io.BytesIO()
        try:
            with zipfile.ZipFile(output, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
                archive.writestr(MANIFEST_ENTRY, json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                for entry in entries:
                    path = workspace / Path(*PurePosixPath(entry["path"]).parts)
                    try:
                        if self._is_linklike(path) or not path.resolve(strict=True).is_relative_to(workspace):
                            raise HTTPException(409, "Un chemin du workspace a changé pendant la sauvegarde.")
                        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                        descriptor = os.open(path, open_flags)
                        with os.fdopen(descriptor, "rb") as source:
                            source_stat = os.fstat(source.fileno())
                            if not stat.S_ISREG(source_stat.st_mode):
                                raise HTTPException(409, "Un fichier spécial est interdit dans un snapshot.")
                            if os.name == "posix" and source_stat.st_nlink > 1:
                                raise HTTPException(409, "Les fichiers liés à l'extérieur du workspace sont interdits.")
                            digest = hashlib.sha256()
                            written = 0
                            with archive.open(entry["path"], mode="w") as destination:
                                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                                    written += len(chunk)
                                    digest.update(chunk)
                                    destination.write(chunk)
                        if written != entry["size"] or digest.hexdigest() != entry["sha256"]:
                            raise HTTPException(409, "Un fichier a changé pendant la création du snapshot. Relancez la sauvegarde.")
                    except HTTPException:
                        raise
                    except OSError as exc:
                        raise HTTPException(409, "Un fichier du workspace est inaccessible pendant la sauvegarde.") from exc
        except HTTPException:
            raise
        except (OSError, zipfile.BadZipFile) as exc:
            raise HTTPException(500, "Impossible de construire l'archive du projet.") from exc

        content = output.getvalue()
        if not content:
            raise HTTPException(500, "L'archive de snapshot est vide.")
        if len(content) > self.max_archive_bytes:
            raise HTTPException(413, "L'archive dépasse la limite de stockage ORIA Code.")
        return content, manifest, hashlib.sha256(content).hexdigest()

    @staticmethod
    def _public_version(row: dict[str, Any]) -> dict[str, Any]:
        """Return version metadata without internal bucket/path details."""
        allowed = (
            "id", "project_id", "version_no", "archive_size", "sha256",
            "manifest", "reason", "comment", "created_at",
        )
        return {key: row[key] for key in allowed if key in row}

    def create_snapshot(
        self,
        user_id: str,
        project_id: str,
        *,
        reason: str = "manual",
        comment: str | None = None,
    ) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        if reason not in ALLOWED_REASONS:
            raise HTTPException(422, "Motif de snapshot invalide.")
        clean_comment = str(comment or "").strip() or None
        if clean_comment is not None and len(clean_comment) > 500:
            raise HTTPException(422, "Le commentaire ne peut pas dépasser 500 caractères.")
        workspace = self._workspace(owner, project, create=False)
        archive_bytes, manifest, digest = self._build_archive(owner, project, workspace, reason)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        storage_path = f"{owner}/{project}/versions/{timestamp}_{uuid4().hex}.zip"
        try:
            self._repo(self.repository.upload_archive, storage_path, archive_bytes)
        except HTTPException:
            # If the upload succeeded but its response was lost, remove the
            # unreferenced immutable object after checking whether a version row exists.
            try:
                existing = self._repo(self.repository.find_version_by_storage_path, owner, project, storage_path)
                if not existing:
                    self._repo(self.repository.remove_archive, storage_path)
            except HTTPException:
                pass
            raise
        try:
            version = self._repo(
                self.repository.commit_version,
                user_id=owner,
                project_id=project,
                storage_path=storage_path,
                archive_size=len(archive_bytes),
                sha256=digest,
                manifest=manifest,
                reason=reason,
                comment=clean_comment,
            )
            return self._public_version(version)
        except HTTPException:
            # The RPC may have committed successfully even if its response was
            # lost. Reconcile by immutable path before attempting compensation.
            try:
                existing = self._repo(self.repository.find_version_by_storage_path, owner, project, storage_path)
                if existing:
                    return self._public_version(existing)
                self._repo(self.repository.remove_archive, storage_path)
            except HTTPException:
                # Preserve the original failure; an orphan can be cleaned by a
                # later storage reconciliation job without exposing it to users.
                pass
            raise

    def list_versions(self, user_id: str, project_id: str) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        rows = self._repo(self.repository.list_versions, owner, project)
        return [self._public_version(row) for row in rows]

    def _owned_version(self, owner: str, project: str, version_id: str) -> dict[str, Any]:
        version = self._uuid(version_id, "version")
        row = self._repo(self.repository.get_version, owner, project, version)
        if row is None:
            raise HTTPException(404, "Version introuvable.")
        if row.get("storage_bucket") != self.repository.BUCKET:
            raise HTTPException(409, "Cette version utilise un emplacement de stockage non autorisé.")
        expected_prefix = f"{owner}/{project}/"
        path = row.get("storage_path")
        if not isinstance(path, str) or not path.startswith(expected_prefix) or ".." in PurePosixPath(path).parts:
            raise HTTPException(409, "Le chemin de cette version est invalide.")
        return row

    def create_download_url(self, user_id: str, project_id: str, version_id: str | None = None) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        project_row = self._owned_project(owner, project)
        if version_id:
            version = self._owned_version(owner, project, version_id)
        else:
            latest_id = project_row.get("latest_version_id")
            if not latest_id:
                raise HTTPException(404, "Ce projet ne possède encore aucun snapshot.")
            version = self._owned_version(owner, project, str(latest_id))
        url = self._repo(self.repository.create_download_url, version["storage_path"], 600)
        return {
            "version_id": version["id"],
            "version_no": version.get("version_no"),
            "archive_size": version.get("archive_size"),
            "expires_in": 600,
            "download_url": url,
        }

    @staticmethod
    def _safe_zip_path(value: str) -> str:
        if not isinstance(value, str) or not value or "\x00" in value or "\\" in value or ":" in value:
            raise HTTPException(422, "L'archive contient un chemin invalide.")
        if value.startswith("/") or value.startswith("~"):
            raise HTTPException(422, "L'archive contient un chemin absolu interdit.")
        parts = value.rstrip("/").split("/")
        if not parts or any(part in {"", ".", ".."} for part in parts):
            raise HTTPException(422, "L'archive contient un chemin traversant interdit.")
        if any(part.endswith((".", " ")) for part in parts):
            raise HTTPException(422, "L'archive contient un segment de chemin invalide.")
        reserved_windows_names = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
        if any(part.split(".", 1)[0].upper() in reserved_windows_names for part in parts):
            raise HTTPException(422, "L'archive contient un nom de fichier réservé par Windows.")
        return PurePosixPath(*parts).as_posix()

    def _extract_and_validate(self, content: bytes, version: dict[str, Any], candidate: Path, project: str) -> None:
        if len(content) != int(version.get("archive_size") or -1):
            raise HTTPException(409, "La taille de l'archive ne correspond pas aux métadonnées du snapshot.")
        digest = hashlib.sha256(content).hexdigest()
        if digest != str(version.get("sha256") or ""):
            raise HTTPException(409, "L'empreinte SHA-256 du snapshot est invalide. Restauration interrompue.")

        db_manifest = version.get("manifest")
        if not isinstance(db_manifest, dict):
            raise HTTPException(409, "Le manifeste du snapshot est absent ou invalide.")
        db_manifest_core = {key: value for key, value in db_manifest.items() if key != "version_no"}

        try:
            with zipfile.ZipFile(io.BytesIO(content), "r") as archive:
                infos = archive.infolist()
                if len(infos) > self.max_file_count + 1:
                    raise HTTPException(413, "Le snapshot contient trop d'entrées.")
                total_uncompressed = sum(info.file_size for info in infos if not info.is_dir())
                if total_uncompressed > self.max_restore_bytes:
                    raise HTTPException(413, "Le contenu décompressé dépasse la limite autorisée.")

                manifest_infos = [info for info in infos if info.filename == MANIFEST_ENTRY]
                if len(manifest_infos) != 1:
                    raise HTTPException(409, "Le manifeste interne du snapshot est absent ou ambigu.")
                raw_manifest = archive.read(manifest_infos[0])
                try:
                    archive_manifest = json.loads(raw_manifest.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise HTTPException(409, "Le manifeste interne du snapshot est illisible.") from exc
                if not isinstance(archive_manifest, dict):
                    raise HTTPException(409, "Le manifeste interne du snapshot est invalide.")
                if archive_manifest != db_manifest_core or archive_manifest.get("project_id") != project:
                    raise HTTPException(409, "Le manifeste interne ne correspond pas aux métadonnées Supabase.")

                expected = {entry["path"]: entry for entry in archive_manifest.get("files", []) if isinstance(entry, dict) and isinstance(entry.get("path"), str)}
                if len(expected) != len(archive_manifest.get("files", [])):
                    raise HTTPException(409, "Le manifeste contient des entrées de fichiers invalides.")
                seen: set[str] = set()
                actual_files: set[str] = set()
                candidate.mkdir(mode=0o700, parents=False, exist_ok=False)

                for info in infos:
                    if info.filename == MANIFEST_ENTRY:
                        continue
                    if info.is_dir():
                        name = self._safe_zip_path(info.filename)
                        if name.startswith("__oria_code__"):
                            raise HTTPException(409, "L'archive contient un dossier de métadonnées réservé.")
                        key = name.casefold()
                        if key in seen:
                            raise HTTPException(409, "L'archive contient des chemins dupliqués.")
                        seen.add(key)
                        (candidate / Path(*PurePosixPath(name).parts)).mkdir(parents=True, exist_ok=True)
                        continue

                    name = self._safe_zip_path(info.filename)
                    key = name.casefold()
                    if key in seen:
                        raise HTTPException(409, "L'archive contient des chemins dupliqués.")
                    seen.add(key)
                    if name not in expected:
                        raise HTTPException(409, "L'archive contient un fichier absent de son manifeste.")
                    if self._exclusion_category(name):
                        raise HTTPException(409, "L'archive contient un fichier exclu par la politique de sécurité.")

                    unix_mode = (info.external_attr >> 16) & 0xFFFF
                    file_type = stat.S_IFMT(unix_mode)
                    if file_type not in {0, stat.S_IFREG}:
                        raise HTTPException(409, "Les liens et fichiers spéciaux sont interdits dans un snapshot.")
                    if info.flag_bits & 0x1:
                        raise HTTPException(409, "Les archives ZIP chiffrées ne sont pas acceptées.")
                    if info.file_size != int(expected[name].get("size") or -1):
                        raise HTTPException(409, "La taille d'un fichier ne correspond pas au manifeste.")

                    target = candidate / Path(*PurePosixPath(name).parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    file_digest = hashlib.sha256()
                    written = 0
                    with archive.open(info, "r") as source, target.open("xb") as destination:
                        for chunk in iter(lambda: source.read(1024 * 1024), b""):
                            written += len(chunk)
                            file_digest.update(chunk)
                            destination.write(chunk)
                    if written != expected[name]["size"] or file_digest.hexdigest() != expected[name]["sha256"]:
                        raise HTTPException(409, "L'intégrité d'un fichier du snapshot est invalide.")
                    actual_files.add(name)

                if actual_files != set(expected):
                    raise HTTPException(409, "Le contenu extrait ne correspond pas au manifeste du snapshot.")
        except HTTPException:
            raise
        except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(409, "L'archive du snapshot est endommagée ou invalide.") from exc

    def _preserve_local_secrets(self, current_workspace: Path, candidate_workspace: Path) -> tuple[int, int]:
        """Copy excluded local secret files into the candidate restore tree.

        Secrets are never uploaded to Storage, but restoring a historical source
        snapshot must not silently delete the current machine's runtime config.
        Only regular, non-linked files inside the assigned workspace are copied.
        """
        preserved_files = 0
        preserved_bytes = 0
        max_preserved_bytes = int(os.getenv("ORIA_CODE_MAX_LOCAL_SECRET_PRESERVE_BYTES", str(20 * 1024 * 1024)))

        for root_text, directories, filenames in os.walk(current_workspace, topdown=True, followlinks=False):
            root = Path(root_text)
            kept: list[str] = []
            for directory_name in sorted(directories):
                directory = root / directory_name
                if directory_name.lower() in IGNORED_DIRECTORIES or self._is_linklike(directory):
                    continue
                relative_directory = directory.relative_to(current_workspace).as_posix()
                if any(self._is_secret_name(part) for part in PurePosixPath(relative_directory).parts):
                    # Descend into credential directories so their local-only
                    # contents survive the restore, but still reject links.
                    kept.append(directory_name)
                    continue
                kept.append(directory_name)
            directories[:] = kept

            relative_root = root.relative_to(current_workspace).as_posix()
            root_parts = () if relative_root == "." else PurePosixPath(relative_root).parts
            inside_secret_directory = any(self._is_secret_name(part) for part in root_parts)

            for filename in sorted(filenames):
                source = root / filename
                if self._is_linklike(source):
                    continue
                relative = source.relative_to(current_workspace).as_posix()
                if not inside_secret_directory and not self._is_secret_name(filename):
                    continue
                try:
                    info = source.stat(follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    if os.name == "posix" and info.st_nlink > 1:
                        continue
                    if preserved_bytes + info.st_size > max_preserved_bytes:
                        raise HTTPException(413, "Les fichiers secrets locaux dépassent la limite de préservation autorisée.")
                    safe_relative = self._safe_zip_path(relative)
                    destination = candidate_workspace / Path(*PurePosixPath(safe_relative).parts)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if destination.exists():
                        raise HTTPException(409, "Un fichier local protégé entre en conflit avec le snapshot restauré.")
                    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                    descriptor = os.open(source, open_flags)
                    with os.fdopen(descriptor, "rb") as input_file, destination.open("xb") as output_file:
                        current_info = os.fstat(input_file.fileno())
                        if not stat.S_ISREG(current_info.st_mode):
                            raise HTTPException(409, "Un fichier protégé n'est plus un fichier ordinaire.")
                        shutil.copyfileobj(input_file, output_file, length=1024 * 1024)
                    shutil.copystat(source, destination, follow_symlinks=False)
                    preserved_files += 1
                    preserved_bytes += info.st_size
                except HTTPException:
                    raise
                except OSError as exc:
                    raise HTTPException(409, "Impossible de préserver un fichier secret local avant restauration.") from exc

        return preserved_files, preserved_bytes

    def restore_version(self, user_id: str, project_id: str, version_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self._owned_project(owner, project)
        selected = self._owned_version(owner, project, version_id)
        resolver = self._resolver()
        workspace = self._workspace(owner, project, create=True)
        root = Path(resolver.root).resolve(strict=True)
        parent = workspace.parent
        if not parent.is_relative_to(root):
            raise HTTPException(409, "Le dossier de restauration sort de la racine autorisée.")

        try:
            content = self._repo(self.repository.download_archive, selected["storage_path"])
        except HTTPException:
            raise
        if len(content) > self.max_archive_bytes:
            raise HTTPException(413, "L'archive dépasse la limite de restauration.")

        candidate = parent / f".{workspace.name}.restore-{uuid4().hex}"
        backup = parent / f".{workspace.name}.backup-{uuid4().hex}"
        try:
            self._extract_and_validate(content, selected, candidate, project)
        except Exception:
            if candidate.exists():
                shutil.rmtree(candidate, ignore_errors=True)
            raise

        # Snapshot the current state only after the selected archive has passed
        # integrity and extraction checks, but before the workspace is swapped.
        backup_version = None
        moved_current = False
        preserved_secret_files = 0
        preserved_secret_bytes = 0
        try:
            # Preserve current machine-local credentials outside Storage. They
            # are excluded from every archive but must not vanish on restore.
            preserved_secret_files, preserved_secret_bytes = self._preserve_local_secrets(workspace, candidate)
            if any(workspace.iterdir()):
                backup_version = self.create_snapshot(
                    owner, project, reason="before_restore",
                    comment=f"Sauvegarde automatique avant restauration de la version {selected.get('version_no')}",
                )
            os.replace(workspace, backup)
            moved_current = True
            os.replace(candidate, workspace)
            # The restored state becomes a new immutable version. Keep the old
            # workspace backup until this post-restore snapshot is confirmed.
            restored_version = self.create_snapshot(
                owner, project, reason="manual",
                comment=f"Restauration de la version {selected.get('version_no')}",
            )
            shutil.rmtree(backup, ignore_errors=True)
            return {
                "restored_version_id": selected["id"],
                "restored_version_no": selected.get("version_no"),
                "backup_version_id": backup_version.get("id") if backup_version else None,
                "current_version": self._public_version(restored_version),
                "workspace_restored": True,
                "preserved_local_secret_files": preserved_secret_files,
                "preserved_local_secret_bytes": preserved_secret_bytes,
                "session_reconnect_required": True,
            }
        except Exception:
            if workspace.exists() and moved_current:
                shutil.rmtree(workspace, ignore_errors=True)
            if moved_current and backup.exists():
                os.replace(backup, workspace)
            elif not moved_current and not workspace.exists() and backup.exists():
                os.replace(backup, workspace)
            if candidate.exists():
                shutil.rmtree(candidate, ignore_errors=True)
            raise
