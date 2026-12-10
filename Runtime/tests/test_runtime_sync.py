from __future__ import annotations

import hashlib
import json
from pathlib import Path

from oria_runtime.config import RuntimeConfig
from oria_runtime.sync import RuntimeSyncEngine, SyncOutbox

PROJECT = "11111111-1111-4111-8111-111111111111"
DEVICE = "22222222-2222-4222-8222-222222222222"


class FakeResponse:
    def __init__(self, body=None, status_code=200):
        self._body = body or {}
        self.status_code = status_code
        self.is_error = status_code >= 400

    def json(self):
        return self._body


class FakeHTTP:
    def __init__(self):
        self.checkpoint = None
        self.manifest = {"format": 1, "project_id": PROJECT, "files": {}}
        self.objects = {}
        self.pending = {}
        self.last_put_headers = {}
        self.storage_conflict_after_write = False

    def request(self, method, url, *, headers=None, params=None, json=None):
        if url.endswith("/latest"):
            return FakeResponse({"success": True, "checkpoint": self.checkpoint, "manifest": self.manifest})
        if url.endswith("/prepare"):
            uploads = []
            for item in json["files"]:
                key = item["sha256"]
                if key not in self.objects:
                    object_path = f"{PROJECT}/objects/{key}/{json['request_id']}"
                    uploads.append({"sha256": key, "storage_path": object_path, "upload_url": f"https://storage.test/{key}"})
            self.pending = {"base": json.get("base_checkpoint_id"), "request_id": json["request_id"], "files": json["files"], "uploads": uploads}
            return FakeResponse({"success": True, **self.pending})
        if url.endswith("/commit"):
            files = {}
            for item in json["files"]:
                key = item["sha256"]
                files[item["path"]] = {
                    "size": item["size"], "sha256": key,
                    "storage_path": f"{PROJECT}/objects/{key}/{self.pending['request_id']}",
                    "content_type": item["content_type"],
                }
            self.manifest = {"format": 1, "project_id": PROJECT, "files": files}
            self.checkpoint = {"id": "33333333-3333-4333-8333-333333333333", "version_no": 1}
            return FakeResponse({"success": True, "checkpoint": self.checkpoint})
        raise AssertionError(url)

    def put(self, url, *, content, headers=None, timeout=None):
        key = url.rsplit("/", 1)[-1]
        self.objects[key] = content.read()
        self.last_put_headers = dict(headers or {})
        if self.storage_conflict_after_write:
            self.storage_conflict_after_write = False
            return FakeResponse({"message": "Asset Already Exists"}, status_code=409)
        return FakeResponse({})


class FakeBackend:
    backend_url = "https://backend.test"

    def __init__(self):
        self.http = FakeHTTP()

    def access_token(self, device_id, key):
        assert device_id == DEVICE
        return "runtime-token"


def test_scan_excludes_secrets_and_dependency_folders(tmp_path):
    workspace = tmp_path / PROJECT
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "main.py").write_text("print('ok')", encoding="utf-8")
    (workspace / ".env").write_text("SECRET=x", encoding="utf-8")
    (workspace / "node_modules").mkdir()
    (workspace / "node_modules" / "large.js").write_text("ignore", encoding="utf-8")
    files = RuntimeSyncEngine.scan_workspace(workspace)
    assert [item["path"] for item in files] == ["src/main.py"]


def test_outbox_reuses_request_id_until_manifest_changes(tmp_path):
    outbox = SyncOutbox(tmp_path / "sync.sqlite3")
    files = [{"path": "a.txt", "size": 1, "sha256": "a" * 64}]
    first = outbox.pending_request(PROJECT, "a" * 64, files)
    same = outbox.pending_request(PROJECT, "a" * 64, files)
    changed = outbox.pending_request(PROJECT, "b" * 64, [{**files[0], "sha256": "b" * 64}])
    assert first == same
    assert changed != first


def test_sync_uploads_changed_files_then_confirms_cloud_checkpoint(tmp_path):
    data = tmp_path / "runtime"
    workspace = data / "Projects" / PROJECT
    workspace.mkdir(parents=True)
    source = workspace / "index.js"
    source.write_text("console.log('hello')", encoding="utf-8")
    config = RuntimeConfig(
        backend_url="https://backend.test", data_dir=data,
        workspace_root=data / "Projects", device_id=DEVICE,
    )
    backend = FakeBackend()
    engine = RuntimeSyncEngine(config, state=None, backend=backend, private_key_provider=lambda: object())
    first = engine.sync_project(PROJECT)
    assert first["status"] == "confirmed"
    second = engine.sync_project(PROJECT)
    assert second["status"] == "unchanged"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert digest in backend.http.objects


def test_conflict_state_is_not_automatically_rebased(tmp_path):
    data = tmp_path / "runtime"
    workspace = data / "Projects" / PROJECT
    workspace.mkdir(parents=True)
    (workspace / "index.js").write_text("local", encoding="utf-8")
    config = RuntimeConfig(
        backend_url="https://backend.test", data_dir=data,
        workspace_root=data / "Projects", device_id=DEVICE,
    )
    backend = FakeBackend()
    engine = RuntimeSyncEngine(config, state=None, backend=backend, private_key_provider=lambda: object())
    engine.outbox.pending_request(PROJECT, "a" * 64, [])
    engine.outbox.mark(PROJECT, "conflict", "other device changed the project")
    result = engine.sync_project(PROJECT)
    assert result == {"status": "conflict", "action_required": True}
    assert backend.http.checkpoint is None


def test_upload_does_not_request_storage_overwrite(tmp_path):
    data = tmp_path / "runtime"
    workspace = data / "Projects" / PROJECT
    workspace.mkdir(parents=True)
    (workspace / "index.js").write_text("hello", encoding="utf-8")
    config = RuntimeConfig(
        backend_url="https://backend.test", data_dir=data,
        workspace_root=data / "Projects", device_id=DEVICE,
    )
    backend = FakeBackend()
    engine = RuntimeSyncEngine(config, state=None, backend=backend, private_key_provider=lambda: object())
    result = engine.sync_project(PROJECT)
    assert result["status"] == "confirmed"
    # The Runtime sends the signed immutable-upload token; no x-upsert override is sent.
    assert "x-upsert" not in backend.http.last_put_headers


def test_sync_confirms_immutable_object_after_lost_upload_ack(tmp_path):
    data = tmp_path / "runtime"
    workspace = data / "Projects" / PROJECT
    workspace.mkdir(parents=True)
    (workspace / "index.js").write_text("immutable", encoding="utf-8")
    config = RuntimeConfig(
        backend_url="https://backend.test", data_dir=data,
        workspace_root=data / "Projects", device_id=DEVICE,
    )
    backend = FakeBackend()
    backend.http.storage_conflict_after_write = True
    engine = RuntimeSyncEngine(config, state=None, backend=backend, private_key_provider=lambda: object())
    result = engine.sync_project(PROJECT)
    assert result["status"] == "confirmed"
