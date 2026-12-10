from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import stat
import time
import threading
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from uuid import uuid4

from .config import RuntimeConfig
from .executor import safe_project_id, safe_relative_path

_IGNORED_DIRS = {
    ".git", ".hg", ".svn", ".ssh", ".aws", ".azure", ".gnupg", ".kube", ".docker", "node_modules", "bower_components", "vendor",
    ".venv", "venv", "env", "__pycache__", ".next", ".nuxt", ".output",
    ".cache", ".turbo", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
    "coverage", "dist", "build", "target", "out", ".remotion",
}
_SECRET_NAMES = {
    ".env", ".netrc", ".pypirc", ".npmrc", "id_rsa", "id_ed25519",
    "credentials", "credentials.json", "service-account.json", "firebase-adminsdk.json",
    "secrets.json", "secrets.yaml", "secrets.yml",
}
_SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}
_MAX_FILE_BYTES = 100 * 1024 * 1024
_MAX_PROJECT_BYTES = 500 * 1024 * 1024
_MAX_FILES = 20_000


class SyncConflictError(RuntimeError):
    pass


class SyncOutbox:
    """Local durable sync intent; source files remain in the workspace."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sync_projects (
                    project_id TEXT PRIMARY KEY,
                    checkpoint_id TEXT,
                    manifest_sha256 TEXT,
                    last_confirmed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS sync_outbox (
                    project_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    files_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    last_error TEXT,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        return db

    def pending_request(self, project_id: str, manifest_hash: str, files: list[dict]) -> str:
        with self._connect() as db:
            row = db.execute("SELECT * FROM sync_outbox WHERE project_id=?", (project_id,)).fetchone()
            if row and row["manifest_sha256"] == manifest_hash:
                request_id = str(row["request_id"])
            else:
                request_id = str(uuid4())
                db.execute(
                    "INSERT INTO sync_outbox(project_id,request_id,manifest_sha256,files_json,status,last_error) VALUES(?,?,?,?, 'pending', NULL) "
                    "ON CONFLICT(project_id) DO UPDATE SET request_id=excluded.request_id, manifest_sha256=excluded.manifest_sha256, files_json=excluded.files_json, status='pending', last_error=NULL, updated_at=CURRENT_TIMESTAMP",
                    (project_id, request_id, manifest_hash, json.dumps(files, ensure_ascii=False, separators=(",", ":"))),
                )
            return request_id

    def get_status(self, project_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT status FROM sync_outbox WHERE project_id=?", (project_id,)).fetchone()
            return str(row[0]) if row else None

    def mark(self, project_id: str, status: str, error: str | None = None):
        with self._connect() as db:
            db.execute(
                "UPDATE sync_outbox SET status=?, last_error=?, updated_at=CURRENT_TIMESTAMP WHERE project_id=?",
                (status, error[:500] if error else None, project_id),
            )

    def confirmed(self, project_id: str, checkpoint_id: str, manifest_hash: str):
        with self._connect() as db:
            db.execute(
                "INSERT INTO sync_projects(project_id,checkpoint_id,manifest_sha256,last_confirmed_at) VALUES(?,?,?,CURRENT_TIMESTAMP) "
                "ON CONFLICT(project_id) DO UPDATE SET checkpoint_id=excluded.checkpoint_id, manifest_sha256=excluded.manifest_sha256, last_confirmed_at=CURRENT_TIMESTAMP",
                (project_id, checkpoint_id, manifest_hash),
            )
            db.execute("UPDATE sync_outbox SET status='confirmed',last_error=NULL,updated_at=CURRENT_TIMESTAMP WHERE project_id=?", (project_id,))


class RuntimeSyncEngine:
    def __init__(self, config: RuntimeConfig, state, backend, private_key_provider: Callable):
        self.config = config
        self.state = state
        self.backend = backend
        self.private_key_provider = private_key_provider
        self.outbox = SyncOutbox(config.data_dir / "runtime-sync.sqlite3")
        # One synchronisation operation at a time per Runtime prevents the
        # task-completion checkpoint and periodic autosave from racing.
        self._sync_lock = threading.Lock()

    def _headers(self) -> dict[str, str]:
        if not self.config.device_id:
            raise RuntimeError("L'appareil Runtime n'est pas associé.")
        token = self.backend.access_token(self.config.device_id, self.private_key_provider())
        return {"Authorization": f"Bearer {token}"}

    def _api(self, method: str, suffix: str, *, params=None, payload=None) -> dict:
        url = self.backend.backend_url + "/oria-code/runtime/sync" + suffix
        response = self.backend.http.request(method, url, headers=self._headers(), params=params, json=payload)
        if response.status_code == 409:
            raise SyncConflictError("Le projet a changé sur le cloud. Les modifications locales restent conservées en attente.")
        if response.is_error:
            raise RuntimeError(f"La synchronisation Oria a répondu avec le statut HTTP {response.status_code}.")
        data = response.json()
        if not isinstance(data, dict) or data.get("success") is not True:
            raise RuntimeError("La réponse de synchronisation Oria est invalide.")
        return data

    @staticmethod
    def _is_secret(name: str) -> bool:
        lower = name.lower()
        if lower in _SECRET_NAMES:
            return True
        if lower.startswith(".env.") and lower not in {".env.example", ".env.sample", ".env.template"}:
            return True
        if Path(lower).suffix in _SECRET_SUFFIXES:
            return True
        if any(token in lower for token in ("secret", "credential", "private_key", "private-key", "access_token", "refresh_token")):
            return True
        return False

    @classmethod
    def scan_workspace(cls, workspace: Path) -> list[dict[str, Any]]:
        workspace.mkdir(parents=True, exist_ok=True)
        root = workspace.resolve(strict=True)
        files: list[dict[str, Any]] = []
        total = 0
        for root_text, directories, filenames in os.walk(root, topdown=True, followlinks=False):
            current = Path(root_text)
            keep: list[str] = []
            for dirname in sorted(directories):
                candidate = current / dirname
                is_junction = getattr(candidate, "is_junction", None)
                relative = candidate.relative_to(root).as_posix()
                if dirname.lower() in _IGNORED_DIRS or cls._is_secret(dirname) or candidate.is_symlink() or (is_junction and is_junction()):
                    continue
                keep.append(dirname)
            directories[:] = keep
            for filename in sorted(filenames):
                source = current / filename
                is_junction = getattr(source, "is_junction", None)
                if cls._is_secret(filename) or source.is_symlink() or (is_junction and is_junction()):
                    continue
                relative = source.relative_to(root).as_posix()
                try:
                    relative = safe_relative_path(relative)
                    if any(part.lower() in _IGNORED_DIRS or cls._is_secret(part) for part in PurePosixPath(relative).parts):
                        continue
                    before = source.stat(follow_symlinks=False)
                    if not stat.S_ISREG(before.st_mode) or before.st_size > _MAX_FILE_BYTES:
                        continue
                    digest = hashlib.sha256()
                    size = 0
                    with source.open("rb") as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            size += len(chunk)
                            digest.update(chunk)
                    after = source.stat(follow_symlinks=False)
                    if size != before.st_size or after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns:
                        # File changed during hashing; retry on the next scan.
                        continue
                    total += size
                    if total > _MAX_PROJECT_BYTES or len(files) >= _MAX_FILES:
                        raise RuntimeError("Le projet dépasse les limites de synchronisation Oria.")
                    files.append({
                        "path": relative,
                        "size": size,
                        "sha256": digest.hexdigest(),
                        "content_type": mimetypes.guess_type(filename)[0] or "application/octet-stream",
                    })
                except (OSError, ValueError):
                    continue
        files.sort(key=lambda item: item["path"])
        return files

    @staticmethod
    def _manifest_hash(files: list[dict]) -> str:
        canonical = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def _latest(self, project_id: str) -> dict:
        return self._api("GET", "/latest", params={"project_id": project_id})

    def restore_if_missing(self, project_id: str) -> bool:
        project = safe_project_id(project_id)
        workspace = self.config.workspace_root / project
        if workspace.exists():
            is_junction = getattr(workspace, "is_junction", None)
            if workspace.is_symlink() or (is_junction and is_junction()):
                raise RuntimeError("Le workspace local est un lien interdit ; restauration automatique refusée.")
            if any(workspace.iterdir()):
                return False
        latest = self._latest(project)
        checkpoint = latest.get("checkpoint")
        manifest = latest.get("manifest") or {}
        if not checkpoint:
            return False
        remote_files = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(remote_files, dict) or not remote_files:
            workspace.mkdir(parents=True, exist_ok=True)
            return False
        self._restore(project, workspace)
        return True

    def _restore(self, project_id: str, workspace: Path):
        response = self._api("POST", "/restore/prepare", payload={"project_id": project_id})
        checkpoint = response.get("checkpoint") or {}
        items = response.get("files")
        if not isinstance(items, list) or len(items) > _MAX_FILES:
            raise RuntimeError("Le manifeste de restauration Oria est invalide ou trop volumineux.")
        seen_paths: set[str] = set()
        total_bytes = 0
        for item in items:
            if not isinstance(item, dict):
                raise RuntimeError("Une entrée du manifeste de restauration est invalide.")
            relative = safe_relative_path(str(item.get("path") or ""))
            if relative in seen_paths or any(part.lower() in _IGNORED_DIRS or self._is_secret(part) for part in PurePosixPath(relative).parts):
                raise RuntimeError("Le manifeste de restauration contient un chemin interdit ou dupliqué.")
            seen_paths.add(relative)
            size = item.get("size")
            digest = str(item.get("sha256") or "").lower()
            if isinstance(size, bool) or not isinstance(size, int) or size < 0 or size > _MAX_FILE_BYTES or not re.fullmatch(r"[a-f0-9]{64}", digest):
                raise RuntimeError("Les métadonnées d'un fichier du checkpoint sont invalides.")
            total_bytes += size
            if total_bytes > _MAX_PROJECT_BYTES:
                raise RuntimeError("Le checkpoint dépasse la limite de taille autorisée.")
        workspace.parent.mkdir(parents=True, exist_ok=True)
        staging = workspace.parent / f".{workspace.name}.restore-{uuid4().hex}"
        staging.mkdir(parents=True, exist_ok=False)
        try:
            for item in items:
                relative = safe_relative_path(str(item.get("path") or ""))
                size = int(item.get("size") or 0)
                digest = str(item.get("sha256") or "")
                url = str(item.get("download_url") or "")
                if not url.startswith("https://") or size < 0 or size > _MAX_FILE_BYTES or not re.fullmatch(r"[a-f0-9]{64}", digest):
                    raise RuntimeError("Une entrée du manifeste de restauration est invalide.")
                target = staging / Path(*PurePosixPath(relative).parts)
                resolved = target.resolve(strict=False)
                if not resolved.is_relative_to(staging.resolve(strict=True)):
                    raise RuntimeError("Le chemin de restauration sort du workspace.")
                target.parent.mkdir(parents=True, exist_ok=True)
                hasher = hashlib.sha256()
                received = 0
                with self.backend.http.stream("GET", url, timeout=120) as download:
                    if download.is_error:
                        raise RuntimeError("Un fichier du checkpoint cloud n'a pas pu être téléchargé.")
                    with target.open("xb") as output:
                        for chunk in download.iter_bytes(1024 * 1024):
                            received += len(chunk)
                            if received > size:
                                raise RuntimeError("Un fichier restauré dépasse la taille annoncée.")
                            hasher.update(chunk)
                            output.write(chunk)
                        output.flush()
                        os.fsync(output.fileno())
                if received != size or hasher.hexdigest() != digest:
                    raise RuntimeError("L'intégrité SHA-256 d'un fichier restauré est invalide.")
            if workspace.exists():
                if any(workspace.iterdir()):
                    raise RuntimeError("Le workspace local contient déjà des fichiers ; restauration automatique refusée.")
                workspace.rmdir()
            os.replace(staging, workspace)
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    def sync_project(self, project_id: str) -> dict[str, Any]:
        project = safe_project_id(project_id)
        with self._sync_lock:
            return self._sync_project_locked(project)

    def _sync_project_locked(self, project: str) -> dict[str, Any]:
        # A two-device checkpoint conflict must be surfaced, not silently
        # rebased and replayed against the other device's latest state.
        if self.outbox.get_status(project) == "conflict":
            return {"status": "conflict", "action_required": True}
        workspace = self.config.workspace_root / project
        workspace.mkdir(parents=True, exist_ok=True)
        self.restore_if_missing(project)
        files = self.scan_workspace(workspace)
        latest = self._latest(project)
        checkpoint = latest.get("checkpoint")
        remote_manifest = latest.get("manifest") or {}
        remote_files = remote_manifest.get("files") if isinstance(remote_manifest, dict) else {}
        remote_files = remote_files if isinstance(remote_files, dict) else {}
        same = len(remote_files) == len(files) and all(
            isinstance(remote_files.get(item["path"]), dict)
            and remote_files[item["path"]].get("sha256") == item["sha256"]
            and int(remote_files[item["path"]].get("size") or 0) == item["size"]
            for item in files
        )
        if same and checkpoint:
            self.outbox.confirmed(project, str(checkpoint["id"]), self._manifest_hash(files))
            return {"status": "unchanged", "checkpoint_id": checkpoint["id"]}
        if not files and not checkpoint:
            return {"status": "empty"}
        files_hash = self._manifest_hash(files)
        request_id = self.outbox.pending_request(project, files_hash, files)
        base_id = checkpoint.get("id") if checkpoint else None
        try:
            prepared = self._api("POST", "/prepare", payload={
                "project_id": project,
                "base_checkpoint_id": base_id,
                "request_id": request_id,
                "files": files,
            })
            by_hash = {item["sha256"]: item for item in files}
            for upload in prepared.get("uploads", []):
                entry = by_hash.get(upload.get("sha256"))
                if entry is None:
                    raise RuntimeError("Le serveur a demandé un fichier absent du manifeste local.")
                source = workspace / Path(*PurePosixPath(entry["path"]).parts)
                last_error = None
                for attempt in range(3):
                    try:
                        is_junction = getattr(source, "is_junction", None)
                        if source.is_symlink() or (is_junction and is_junction()):
                            raise RuntimeError("Un fichier est devenu un lien pendant la synchronisation.")
                        with source.open("rb") as file_handle:
                            before = os.fstat(file_handle.fileno())
                            if not stat.S_ISREG(before.st_mode) or before.st_size > _MAX_FILE_BYTES:
                                raise RuntimeError("Le fichier local n'est plus un fichier ordinaire autorisé.")
                            size_now = 0
                            digest_now = hashlib.sha256()
                            for chunk in iter(lambda: file_handle.read(1024 * 1024), b""):
                                size_now += len(chunk)
                                digest_now.update(chunk)
                            after_hash = os.fstat(file_handle.fileno())
                            if (size_now != entry["size"] or digest_now.hexdigest() != entry["sha256"]
                                or after_hash.st_size != before.st_size or after_hash.st_mtime_ns != before.st_mtime_ns):
                                raise RuntimeError("Un fichier a changé pendant la synchronisation ; le prochain cycle le reprendra.")
                            file_handle.seek(0)
                            response = self.backend.http.put(
                                upload["upload_url"], content=file_handle,
                                headers={"Content-Type": entry["content_type"]},
                                timeout=180,
                            )
                            if response.status_code in {400, 409}:
                                # Storage may have accepted a previous PUT even
                                # if its success response was lost. The upload
                                # URL is scoped to a unique immutable object;
                                # let the backend hash-check it before commit.
                                after_upload = os.fstat(file_handle.fileno())
                                if after_upload.st_size != before.st_size or after_upload.st_mtime_ns != before.st_mtime_ns:
                                    raise RuntimeError("Le fichier local a changé pendant son transfert ; aucun checkpoint ne sera confirmé.")
                                last_error = None
                                break
                            if response.is_error:
                                raise RuntimeError(f"Storage a répondu HTTP {response.status_code}.")
                            after_upload = os.fstat(file_handle.fileno())
                            if after_upload.st_size != before.st_size or after_upload.st_mtime_ns != before.st_mtime_ns:
                                raise RuntimeError("Le fichier local a changé pendant son transfert ; aucun checkpoint ne sera confirmé.")
                        last_error = None
                        break
                    except Exception as exc:
                        last_error = exc
                        if isinstance(exc, RuntimeError) and ("changé pendant" in str(exc) or "lien pendant" in str(exc)):
                            break
                        time.sleep(1 + attempt * 2)
                if last_error:
                    raise RuntimeError("Un fichier n'a pas pu être transféré de façon vérifiée.") from last_error
            committed = self._api("POST", "/commit", payload={
                "project_id": project,
                "base_checkpoint_id": base_id,
                "request_id": request_id,
                "files": files,
            })
            result = committed.get("checkpoint") or {}
            self.outbox.confirmed(project, str(result.get("id") or ""), files_hash)
            return {"status": "confirmed", "checkpoint_id": result.get("id"), "version_no": result.get("version_no")}
        except SyncConflictError as exc:
            self.outbox.mark(project, "conflict", str(exc))
            raise
        except Exception as exc:
            self.outbox.mark(project, "pending", str(exc))
            raise

    @staticmethod
    def _hash_file(path: Path) -> tuple[int, str]:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        return size, digest.hexdigest()
