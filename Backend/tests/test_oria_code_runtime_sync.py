from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.oria_code_runtime_sync_service import OriaCodeRuntimeSyncService

OWNER = str(uuid4())
DEVICE = str(uuid4())
PROJECT = str(uuid4())


class FakeSyncRepository:
    def __init__(self):
        self.latest = None
        self.objects = {}
        self.requests = {}
        self.upload_urls = {}

    def get_project(self, user_id, project_id):
        assert user_id == OWNER and project_id == PROJECT
        return {"id": PROJECT, "user_id": OWNER, "status": "active"}

    def get_latest_checkpoint(self, user_id, project_id):
        return self.latest

    def get_checkpoint_by_request(self, device_id, request_id):
        return self.requests.get((device_id, request_id))

    def create_signed_upload_url(self, path):
        url = "https://storage.test/upload/" + path.split("/")[-1]
        self.upload_urls[url] = path
        return url

    def download_object(self, path):
        if path not in self.objects:
            raise RuntimeError("missing object")
        return self.objects[path]

    def create_signed_download_url(self, path, expires_in=900):
        return "https://storage.test/download/" + path.split("/")[-1]

    def commit_checkpoint(self, **kwargs):
        row = {
            "id": str(uuid4()), "project_id": kwargs["project_id"],
            "user_id": kwargs["user_id"], "device_id": kwargs["device_id"],
            "request_id": kwargs["request_id"], "version_no": (self.latest or {}).get("version_no", 0) + 1,
            "manifest": kwargs["manifest"], "manifest_sha256": kwargs["manifest_sha256"],
            "total_bytes": kwargs["total_bytes"], "file_count": kwargs["file_count"],
            "created_at": "2026-12-08T00:00:00Z",
        }
        self.latest = row
        self.requests[(kwargs["device_id"], kwargs["request_id"])] = row
        return row


def test_prepare_and_commit_checkpoint_after_sha_verification():
    repo = FakeSyncRepository()
    service = OriaCodeRuntimeSyncService(repo)
    device = {"id": DEVICE, "user_id": OWNER, "status": "active"}
    body = b"console.log('oria')\n"
    digest = hashlib.sha256(body).hexdigest()
    files = [{"path": "src/index.js", "size": len(body), "sha256": digest}]
    request_id = str(uuid4())
    prepared = service.prepare_sync(device, {"project_id": PROJECT, "base_checkpoint_id": None, "request_id": request_id, "files": files})
    assert len(prepared["uploads"]) == 1
    storage_path = prepared["uploads"][0]["storage_path"]
    repo.objects[storage_path] = body
    committed = service.commit_sync(device, {
        "project_id": PROJECT, "base_checkpoint_id": None,
        "request_id": request_id, "files": files,
    })
    assert committed["confirmed"] is True
    assert committed["checkpoint"]["version_no"] == 1
    assert repo.latest["manifest"]["files"]["src/index.js"]["sha256"] == digest


def test_commit_rejects_storage_content_with_wrong_hash():
    repo = FakeSyncRepository()
    service = OriaCodeRuntimeSyncService(repo)
    device = {"id": DEVICE, "user_id": OWNER, "status": "active"}
    expected = b"good"
    digest = hashlib.sha256(expected).hexdigest()
    request_id = str(uuid4())
    prepared = service.prepare_sync(device, {
        "project_id": PROJECT, "base_checkpoint_id": None, "request_id": request_id,
        "files": [{"path": "src/a.txt", "size": len(expected), "sha256": digest}],
    })
    repo.objects[prepared["uploads"][0]["storage_path"]] = b"tampered"
    with pytest.raises(HTTPException) as exc:
        service.commit_sync(device, {
            "project_id": PROJECT, "base_checkpoint_id": None,
            "request_id": request_id,
            "files": [{"path": "src/a.txt", "size": len(expected), "sha256": digest}],
        })
    assert exc.value.status_code == 409


def test_prepare_rejects_secret_and_path_traversal():
    service = OriaCodeRuntimeSyncService(FakeSyncRepository())
    device = {"id": DEVICE, "user_id": OWNER}
    with pytest.raises(HTTPException) as exc:
        service.prepare_sync(device, {
            "project_id": PROJECT, "base_checkpoint_id": None, "request_id": str(uuid4()),
            "files": [{"path": ".env", "size": 1, "sha256": "a" * 64}],
        })
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc2:
        service.prepare_sync(device, {
            "project_id": PROJECT, "base_checkpoint_id": None, "request_id": str(uuid4()),
            "files": [{"path": "../secret", "size": 1, "sha256": "a" * 64}],
        })
    assert exc2.value.status_code == 422


def test_prepare_requires_latest_checkpoint_cursor():
    repo = FakeSyncRepository()
    repo.latest = {"id": str(uuid4()), "manifest": {"format": 1, "files": {}}, "version_no": 1}
    service = OriaCodeRuntimeSyncService(repo)
    device = {"id": DEVICE, "user_id": OWNER}
    with pytest.raises(HTTPException) as exc:
        service.prepare_sync(device, {"project_id": PROJECT, "base_checkpoint_id": None, "request_id": str(uuid4()), "files": []})
    assert exc.value.status_code == 409


def test_request_replay_returns_same_checkpoint():
    repo = FakeSyncRepository()
    service = OriaCodeRuntimeSyncService(repo)
    device = {"id": DEVICE, "user_id": OWNER}
    body = b"same"
    digest = hashlib.sha256(body).hexdigest()
    request_id = str(uuid4())
    path = f"{OWNER}/{PROJECT}/objects/{digest}/{request_id}"
    repo.objects[path] = body
    payload = {
        "project_id": PROJECT, "base_checkpoint_id": None,
        "request_id": request_id,
        "files": [{"path": "a.txt", "size": len(body), "sha256": digest}],
    }
    first = service.commit_sync(device, payload)
    replay = service.commit_sync(device, payload)
    assert first["checkpoint"]["id"] == replay["checkpoint"]["id"]
    assert replay["duplicate"] is True


def test_new_full_manifest_records_deleted_paths_as_tombstones():
    repo = FakeSyncRepository()
    service = OriaCodeRuntimeSyncService(repo)
    device = {"id": DEVICE, "user_id": OWNER, "status": "active"}
    body = b"will be removed"
    digest = hashlib.sha256(body).hexdigest()
    request_id = str(uuid4())
    path = f"{OWNER}/{PROJECT}/objects/{digest}/{request_id}"
    repo.objects[path] = body
    first = service.commit_sync(device, {
        "project_id": PROJECT,
        "base_checkpoint_id": None,
        "request_id": request_id,
        "files": [{"path": "src/remove-me.txt", "size": len(body), "sha256": digest}],
    })
    latest_id = first["checkpoint"]["id"]
    second_request_id = str(uuid4())
    second = service.commit_sync(device, {
        "project_id": PROJECT,
        "base_checkpoint_id": latest_id,
        "request_id": second_request_id,
        "files": [],
    })
    assert second["confirmed"] is True
    assert repo.latest["manifest"]["files"] == {}
    assert repo.latest["manifest"]["tombstones"] == ["src/remove-me.txt"]


def test_replayed_request_is_not_reported_as_latest_after_another_device_commits():
    repo = FakeSyncRepository()
    service = OriaCodeRuntimeSyncService(repo)
    device = {"id": DEVICE, "user_id": OWNER}
    body = b"original"
    digest = hashlib.sha256(body).hexdigest()
    request_id = str(uuid4())
    object_path = f"{OWNER}/{PROJECT}/objects/{digest}/{request_id}"
    repo.objects[object_path] = body
    original = service.commit_sync(device, {
        "project_id": PROJECT, "base_checkpoint_id": None,
        "request_id": request_id,
        "files": [{"path": "src/app.txt", "size": len(body), "sha256": digest}],
    })
    repo.latest = {
        **repo.latest,
        "id": str(uuid4()),
        "version_no": 2,
        "manifest": {"format": "1", "project_id": PROJECT, "files": {}},
    }
    with pytest.raises(HTTPException) as exc:
        service.commit_sync(device, {
            "project_id": PROJECT, "base_checkpoint_id": None,
            "request_id": request_id,
            "files": [{"path": "src/app.txt", "size": len(body), "sha256": digest}],
        })
    assert exc.value.status_code == 409


def test_reintroduced_content_after_tombstone_gets_new_immutable_object_path():
    repo = FakeSyncRepository()
    service = OriaCodeRuntimeSyncService(repo)
    device = {"id": DEVICE, "user_id": OWNER, "status": "active"}
    body = b"reappears"
    digest = hashlib.sha256(body).hexdigest()
    first_request = str(uuid4())
    prepared_first = service.prepare_sync(device, {
        "project_id": PROJECT, "base_checkpoint_id": None, "request_id": first_request,
        "files": [{"path": "src/file.txt", "size": len(body), "sha256": digest}],
    })
    first_path = prepared_first["uploads"][0]["storage_path"]
    repo.objects[first_path] = body
    first = service.commit_sync(device, {
        "project_id": PROJECT, "base_checkpoint_id": None, "request_id": first_request,
        "files": [{"path": "src/file.txt", "size": len(body), "sha256": digest}],
    })
    deleted_request = str(uuid4())
    deleted = service.commit_sync(device, {
        "project_id": PROJECT, "base_checkpoint_id": first["checkpoint"]["id"],
        "request_id": deleted_request, "files": [],
    })
    second_request = str(uuid4())
    prepared_second = service.prepare_sync(device, {
        "project_id": PROJECT, "base_checkpoint_id": deleted["checkpoint"]["id"],
        "request_id": second_request,
        "files": [{"path": "src/file.txt", "size": len(body), "sha256": digest}],
    })
    second_path = prepared_second["uploads"][0]["storage_path"]
    assert second_path != first_path
    assert second_path.endswith(second_request)
