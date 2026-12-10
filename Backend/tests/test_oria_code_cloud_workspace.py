from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.oria_code_cloud_workspace_service import OriaCodeCloudWorkspaceService

OWNER = str(uuid4())
PROJECT = str(uuid4())


class FakeProjectRepository:
    def get_project(self, owner, project):
        if owner != OWNER or project != PROJECT:
            return None
        return {"id": PROJECT, "user_id": OWNER, "status": "active"}


class FakeSyncRepository:
    def __init__(self, files):
        self.objects = {}
        manifest_files = {}
        for path, content in files.items():
            digest = hashlib.sha256(content).hexdigest()
            storage_path = f"{OWNER}/{PROJECT}/objects/{digest}/test"
            self.objects[storage_path] = content
            manifest_files[path] = {
                "storage_path": storage_path,
                "size": len(content),
                "sha256": digest,
                "content_type": "text/plain; charset=utf-8",
            }
        self.checkpoint = {
            "id": str(uuid4()), "version_no": 3,
            "created_at": "2026-12-09T20:00:00+00:00",
            "file_count": len(manifest_files), "total_bytes": sum(x["size"] for x in manifest_files.values()),
            "manifest_sha256": "a" * 64,
            "manifest": {"format": 1, "project_id": PROJECT, "files": manifest_files},
        }

    def get_latest_checkpoint(self, owner, project):
        return self.checkpoint

    def download_object(self, storage_path):
        return self.objects[storage_path]


def make_service(files):
    return OriaCodeCloudWorkspaceService(
        project_repository=FakeProjectRepository(),
        sync_repository=FakeSyncRepository(files),
    )


def test_cloud_file_browser_lists_only_direct_children_and_synthesizes_directories():
    service = make_service({
        "README.md": b"Read me",
        "src/app.ts": b"export const app = true;",
        "src/components/button.tsx": b"export function Button() {}",
        ".env": b"SECRET=not-returned",
        "node_modules/pkg/index.js": b"ignored",
    })
    root = service.list_files(OWNER, PROJECT)
    assert [item["path"] for item in root] == ["src", "README.md"]
    nested = service.list_files(OWNER, PROJECT, "src")
    assert [item["path"] for item in nested] == ["src/components", "src/app.ts"]


def test_cloud_file_browser_reads_and_verifies_text_from_private_storage():
    service = make_service({"src/app.ts": "export const answer = 42;".encode()})
    result = service.read_text_file(OWNER, PROJECT, "src/app.ts")
    assert result["content"] == "export const answer = 42;"
    assert result["encoding"] == "utf-8"


def test_cloud_file_browser_refuses_secret_and_binary_preview():
    service = make_service({".env": b"API_KEY=x", "image.bin": b"\x00\x01"})
    with pytest.raises(HTTPException) as secret:
        service.read_text_file(OWNER, PROJECT, ".env")
    assert secret.value.status_code == 403
    with pytest.raises(HTTPException) as binary:
        service.read_text_file(OWNER, PROJECT, "image.bin")
    assert binary.value.status_code == 415


def test_cloud_file_browser_reports_checkpoint_integrity_metadata():
    service = make_service({"README.md": b"Read me"})
    info = service.checkpoint_info(OWNER, PROJECT)
    assert info["version_no"] == 3
    assert info["file_count"] == 1


def test_cloud_file_browser_rejects_path_traversal():
    service = make_service({"README.md": b"Read me"})
    with pytest.raises(HTTPException) as error:
        service.list_files(OWNER, PROJECT, "../other")
    assert error.value.status_code == 422
