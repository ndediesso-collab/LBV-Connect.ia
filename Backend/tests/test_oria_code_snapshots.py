from __future__ import annotations

import hashlib
import io
import json
import zipfile
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.oria_code_snapshot_service import (
    MANIFEST_ENTRY,
    OriaCodeSnapshotService,
)

OWNER_A = str(uuid4())
OWNER_B = str(uuid4())
PROJECT_A = str(uuid4())
PROJECT_B = str(uuid4())


@dataclass
class Workspace:
    user_id: str
    project_id: str
    directory: Path


class FakeWorkspaceResolver:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def resolve(self, user_id: str, project_id: str, *, create: bool = False):
        directory = self.root / user_id / project_id
        if create:
            directory.mkdir(parents=True, exist_ok=True)
        if not directory.exists():
            raise FileNotFoundError("workspace missing")
        return Workspace(user_id, project_id, directory.resolve())


class FakeSnapshotRepository:
    BUCKET = "oria-code"

    def __init__(self, projects=None):
        self.projects = deepcopy(projects or {})
        self.versions = {}
        self.objects = {}
        self.next_version = {}

    def get_project(self, user_id, project_id):
        row = self.projects.get(project_id)
        if not row or row["user_id"] != user_id:
            return None
        return deepcopy(row)

    def list_versions(self, user_id, project_id):
        rows = [deepcopy(row) for row in self.versions.values()
                if row["user_id"] == user_id and row["project_id"] == project_id]
        return sorted(rows, key=lambda row: row["version_no"], reverse=True)

    def get_version(self, user_id, project_id, version_id):
        row = self.versions.get(version_id)
        if not row or row["user_id"] != user_id or row["project_id"] != project_id:
            return None
        return deepcopy(row)

    def find_version_by_storage_path(self, user_id, project_id, storage_path):
        for row in self.versions.values():
            if row["user_id"] == user_id and row["project_id"] == project_id and row["storage_path"] == storage_path:
                return deepcopy(row)
        return None

    def upload_archive(self, storage_path, content):
        if storage_path in self.objects:
            raise RuntimeError("immutable object already exists")
        self.objects[storage_path] = bytes(content)

    def commit_version(self, **kwargs):
        key = (kwargs["user_id"], kwargs["project_id"])
        next_no = self.next_version.get(key, 0) + 1
        self.next_version[key] = next_no
        version_id = str(uuid4())
        row = {
            "id": version_id,
            "project_id": kwargs["project_id"],
            "user_id": kwargs["user_id"],
            "version_no": next_no,
            "storage_bucket": "oria-code",
            "storage_path": kwargs["storage_path"],
            "archive_size": kwargs["archive_size"],
            "sha256": kwargs["sha256"],
            "manifest": {**deepcopy(kwargs["manifest"]), "version_no": next_no},
            "reason": kwargs["reason"],
            "comment": kwargs["comment"],
        }
        self.versions[version_id] = deepcopy(row)
        self.projects[kwargs["project_id"]]["latest_version_id"] = version_id
        return row

    def remove_archive(self, storage_path):
        self.objects.pop(storage_path, None)

    def download_archive(self, storage_path):
        return self.objects[storage_path]

    def create_download_url(self, storage_path, expires_in):
        return f"https://storage.example.test/{storage_path}?expires={expires_in}"


def project(project_id=PROJECT_A, user_id=OWNER_A):
    return {"id": project_id, "user_id": user_id, "status": "active", "latest_version_id": None}


def make_service(tmp_path: Path, repo=None):
    repo = repo or FakeSnapshotRepository({PROJECT_A: project()})
    resolver = FakeWorkspaceResolver(tmp_path / "workspaces")
    (resolver.root / OWNER_A / PROJECT_A).mkdir(parents=True, exist_ok=True)
    return OriaCodeSnapshotService(repo, workspace_resolver=resolver), repo, resolver.root / OWNER_A / PROJECT_A


def test_snapshot_uploads_immutable_zip_manifest_and_skips_secrets_and_caches(tmp_path):
    service, repo, workspace = make_service(tmp_path)
    (workspace / "src").mkdir()
    (workspace / "src" / "main.py").write_text("print('oria')\n", encoding="utf-8")
    (workspace / ".env").write_text("SUPABASE_SERVICE_ROLE_KEY=never-upload", encoding="utf-8")
    (workspace / ".env.example").write_text("SUPABASE_URL=\n", encoding="utf-8")
    (workspace / "node_modules").mkdir()
    (workspace / "node_modules" / "large.js").write_text("ignored", encoding="utf-8")
    (workspace / "id_rsa").write_text("private", encoding="utf-8")

    version = service.create_snapshot(OWNER_A, PROJECT_A, reason="manual", comment="Premier état")
    archive_bytes = repo.objects[repo.versions[version["id"]]["storage_path"]]
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        names = set(archive.namelist())
        assert "src/main.py" in names
        assert ".env.example" in names
        assert ".env" not in names
        assert "id_rsa" not in names
        assert not any(name.startswith("node_modules/") for name in names)
        manifest = json.loads(archive.read(MANIFEST_ENTRY))

    assert version["version_no"] == 1
    assert version["comment"] == "Premier état"
    assert "storage_path" not in version and "storage_bucket" not in version
    assert manifest["project_id"] == PROJECT_A
    assert [item["path"] for item in manifest["files"]] == [".env.example", "src/main.py"]
    assert manifest["excluded"]["secret"] >= 2
    assert version["sha256"] == hashlib.sha256(archive_bytes).hexdigest()


def test_list_and_signed_download_are_owner_scoped(tmp_path):
    service, repo, workspace = make_service(tmp_path)
    (workspace / "index.html").write_text("<h1>Oria</h1>", encoding="utf-8")
    version = service.create_snapshot(OWNER_A, PROJECT_A)

    rows = service.list_versions(OWNER_A, PROJECT_A)
    assert [row["id"] for row in rows] == [version["id"]]
    download = service.create_download_url(OWNER_A, PROJECT_A)
    assert download["version_id"] == version["id"]
    assert download["expires_in"] == 600
    assert download["download_url"].startswith("https://")

    with pytest.raises(HTTPException) as error:
        service.list_versions(OWNER_B, PROJECT_A)
    assert error.value.status_code == 404

    with pytest.raises(HTTPException) as error:
        service.create_download_url(OWNER_B, PROJECT_A, version["id"])
    assert error.value.status_code == 404


def test_restore_creates_pre_restore_checkpoint_and_new_current_version(tmp_path):
    service, repo, workspace = make_service(tmp_path)
    (workspace / "src").mkdir()
    (workspace / "src" / "app.py").write_text("original = True\n", encoding="utf-8")
    original = service.create_snapshot(OWNER_A, PROJECT_A, comment="Etat initial")

    (workspace / "src" / "app.py").write_text("original = False\n", encoding="utf-8")
    (workspace / "new.txt").write_text("travail récent", encoding="utf-8")
    result = service.restore_version(OWNER_A, PROJECT_A, original["id"])

    assert (workspace / "src" / "app.py").read_text(encoding="utf-8") == "original = True\n"
    assert not (workspace / "new.txt").exists()
    assert result["workspace_restored"] is True
    assert result["session_reconnect_required"] is True
    assert result["backup_version_id"] is not None
    assert result["current_version"]["version_no"] == 3
    assert len(repo.versions) == 3  # initial + pre-restore checkpoint + restored state


def test_restore_preserves_local_secrets_without_uploading_them(tmp_path):
    service, repo, workspace = make_service(tmp_path)
    (workspace / "app.py").write_text("version one", encoding="utf-8")
    (workspace / ".env").write_text("API_TOKEN=current-local-secret", encoding="utf-8")
    (workspace / "config").mkdir()
    (workspace / "config" / "credentials").mkdir()
    (workspace / "config" / "credentials" / "account.json").write_text('{"token":"local"}', encoding="utf-8")
    version = service.create_snapshot(OWNER_A, PROJECT_A)

    # Move the live files forward while keeping a different machine-local secret.
    (workspace / "app.py").write_text("version two", encoding="utf-8")
    (workspace / ".env").write_text("API_TOKEN=new-local-secret", encoding="utf-8")

    result = service.restore_version(OWNER_A, PROJECT_A, version["id"])

    assert (workspace / "app.py").read_text(encoding="utf-8") == "version one"
    assert (workspace / ".env").read_text(encoding="utf-8") == "API_TOKEN=new-local-secret"
    assert (workspace / "config" / "credentials" / "account.json").read_text(encoding="utf-8") == '{"token":"local"}'
    assert result["preserved_local_secret_files"] == 2
    assert result["preserved_local_secret_bytes"] > 0
    # Local secrets are never included in the committed archive.
    restored_row = repo.versions[result["current_version"]["id"]]
    restored_archive = repo.objects[restored_row["storage_path"]]
    with zipfile.ZipFile(io.BytesIO(restored_archive)) as archive:
        names = set(archive.namelist())
        assert ".env" not in names
        assert "config/credentials/account.json" not in names


def test_restore_rejects_corrupted_archive_without_changing_workspace(tmp_path):
    service, repo, workspace = make_service(tmp_path)
    (workspace / "keep.txt").write_text("current", encoding="utf-8")
    version = service.create_snapshot(OWNER_A, PROJECT_A)
    storage_path = repo.versions[version["id"]]["storage_path"]
    corrupted = bytearray(repo.objects[storage_path])
    corrupted[-1] ^= 0xFF
    repo.objects[storage_path] = bytes(corrupted)

    with pytest.raises(HTTPException) as error:
        service.restore_version(OWNER_A, PROJECT_A, version["id"])
    assert error.value.status_code == 409
    assert (workspace / "keep.txt").read_text(encoding="utf-8") == "current"


def test_restore_rejects_zip_path_traversal_even_with_matching_archive_hash(tmp_path):
    service, repo, workspace = make_service(tmp_path)
    (workspace / "keep.txt").write_text("current", encoding="utf-8")
    version = service.create_snapshot(OWNER_A, PROJECT_A)

    manifest = {
        "manifest_version": 1,
        "project_id": PROJECT_A,
        "created_at": "2026-12-08T00:00:00+00:00",
        "reason": "manual",
        "files": [{"path": "../escaped.txt", "type": "file", "size": 4, "sha256": hashlib.sha256(b"evil").hexdigest(), "mime_type": "text/plain"}],
        "excluded": {"secret": 0, "cache_or_dependency": 0, "symlink": 0, "reserved_metadata": 0},
    }
    forged = io.BytesIO()
    with zipfile.ZipFile(forged, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST_ENTRY, json.dumps(manifest))
        archive.writestr("../escaped.txt", b"evil")
    forged_bytes = forged.getvalue()
    row = repo.versions[version["id"]]
    row["manifest"] = {**manifest, "version_no": version["version_no"]}
    row["archive_size"] = len(forged_bytes)
    row["sha256"] = hashlib.sha256(forged_bytes).hexdigest()
    repo.objects[row["storage_path"]] = forged_bytes

    with pytest.raises(HTTPException) as error:
        service.restore_version(OWNER_A, PROJECT_A, version["id"])
    assert error.value.status_code == 422
    assert (workspace / "keep.txt").read_text(encoding="utf-8") == "current"
    assert not (tmp_path / "workspaces" / OWNER_A / "escaped.txt").exists()


def test_snapshot_rejects_archived_or_foreign_project(tmp_path):
    archived_repo = FakeSnapshotRepository({PROJECT_A: {**project(), "status": "archived"}})
    service, _, workspace = make_service(tmp_path, archived_repo)
    with pytest.raises(HTTPException) as error:
        service.create_snapshot(OWNER_A, PROJECT_A)
    assert error.value.status_code == 409

    with pytest.raises(HTTPException) as error:
        service.create_snapshot(OWNER_B, PROJECT_A)
    assert error.value.status_code == 404


def test_snapshot_rejects_invalid_reason_and_overlong_comment(tmp_path):
    service, _, workspace = make_service(tmp_path)
    with pytest.raises(HTTPException) as error:
        service.create_snapshot(OWNER_A, PROJECT_A, reason="something")
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        service.create_snapshot(OWNER_A, PROJECT_A, comment="x" * 501)
    assert error.value.status_code == 422


def test_restore_rolls_back_workspace_if_post_restore_snapshot_cannot_be_committed(tmp_path):
    class FailThirdCommitRepository(FakeSnapshotRepository):
        def __init__(self, projects=None):
            super().__init__(projects)
            self.commit_count = 0

        def commit_version(self, **kwargs):
            self.commit_count += 1
            if self.commit_count == 3:
                raise RuntimeError("simulated database outage after restore")
            return super().commit_version(**kwargs)

    repo = FailThirdCommitRepository({PROJECT_A: project()})
    service, repo, workspace = make_service(tmp_path, repo)
    (workspace / "app.py").write_text("saved = True\n", encoding="utf-8")
    original = service.create_snapshot(OWNER_A, PROJECT_A)

    (workspace / "app.py").write_text("unsaved = True\n", encoding="utf-8")
    with pytest.raises(HTTPException) as error:
        service.restore_version(OWNER_A, PROJECT_A, original["id"])

    assert error.value.status_code == 503
    assert (workspace / "app.py").read_text(encoding="utf-8") == "unsaved = True\n"
    assert repo.projects[PROJECT_A]["latest_version_id"] in repo.versions
    assert repo.versions[repo.projects[PROJECT_A]["latest_version_id"]]["reason"] == "before_restore"
