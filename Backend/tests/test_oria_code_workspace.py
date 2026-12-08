from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from app.repositories.oria_code_workspace_repository import OriaCodeWorkspaceRepository
from app.services.oria_code_workspace_service import OriaCodeWorkspaceService
from app.services.oria_code_opencode_client import (
    OpenCodeRequestError,
    OriaCodeOpenCodeClient,
    UnsafeWorkspacePathError,
)
import httpx

USER_ID = "11111111-1111-4111-8111-111111111111"
PROJECT_ID = "22222222-2222-4222-8222-222222222222"
SESSION_ID = "ses_abc123"


class FakeRepository:
    def __init__(self, project=None):
        self.project = project or {
            "id": PROJECT_ID,
            "user_id": USER_ID,
            "name": "Projet test",
            "status": "active",
            "opencode_session_id": None,
        }
        self.saved_sessions = []

    def get_project(self, user_id, project_id):
        if user_id != USER_ID or project_id != PROJECT_ID:
            return None
        return dict(self.project)

    def save_session(self, user_id, project_id, session_id):
        if user_id != USER_ID or project_id != PROJECT_ID:
            return None
        self.saved_sessions.append(session_id)
        self.project["opencode_session_id"] = session_id
        return dict(self.project)


class FakeSnapshotService:
    def __init__(self, *, versions=None, workspace_missing=False):
        self.versions = versions or []
        self.workspace_missing = workspace_missing
        self.restored = []
        self.root = None

    def list_versions(self, owner, project):
        return list(self.versions)

    def _resolver(self):
        class Resolver:
            def __init__(self, root): self.root = root
        return Resolver(self.root)

    def restore_version(self, owner, project, version_id):
        self.restored.append((owner, project, version_id))
        self.workspace_missing = False
        return {"workspace_restored": True}


class FakeOpenCode:
    def __init__(self, *, existing_session=None, files=None, content=None):
        self.existing_session = existing_session
        self.files = files or []
        self.content = content if content is not None else b"hello"
        self.created = 0
        self.get_calls = []
        self.list_calls = []
        self.read_calls = []
        self.closed = False

    def get_session(self, owner, project, session_id):
        self.get_calls.append((owner, project, session_id))
        if isinstance(self.existing_session, Exception):
            raise self.existing_session
        if self.existing_session is None:
            raise OpenCodeRequestError("missing", status_code=404)
        return self.existing_session

    def create_session(self, owner, project, *, title):
        self.created += 1
        return {"id": SESSION_ID, "title": title}

    def list_files(self, owner, project, *, relative_directory=""):
        self.list_calls.append(relative_directory)
        return list(self.files)

    def read_file(self, owner, project, path):
        self.read_calls.append(path)
        return self.content

    def close(self):
        self.closed = True


def test_workspace_repository_owner_scope_and_session_validation():
    class Query:
        def __init__(self, table):
            self.table_name = table
            self.filters = []
            self.payload = None
        def select(self, fields): return self
        def update(self, payload): self.payload = payload; return self
        def eq(self, field, value): self.filters.append((field, value)); return self
        def limit(self, count): return self
        def execute(self):
            return {"data": [{"id": PROJECT_ID, "user_id": USER_ID, "opencode_session_id": SESSION_ID}]}

    class Client:
        def __init__(self): self.query = None
        def table(self, name): self.query = Query(name); return self.query

    client = Client()
    repository = OriaCodeWorkspaceRepository(client)
    row = repository.save_session(USER_ID, PROJECT_ID, SESSION_ID)
    assert row["opencode_session_id"] == SESSION_ID
    assert client.query.payload == {"opencode_session_id": SESSION_ID}
    assert ("user_id", USER_ID) in client.query.filters
    with pytest.raises(ValueError):
        repository.save_session(USER_ID, PROJECT_ID, "../session")


def test_connect_session_creates_idle_session_and_persists_id():
    repo = FakeRepository()
    client = FakeOpenCode()
    service = OriaCodeWorkspaceService(repo, client_factory=lambda: client, snapshot_service=FakeSnapshotService())
    result = service.connect_session(USER_ID, PROJECT_ID)
    assert result == {
        "session_id": SESSION_ID,
        "title": "Projet test",
        "reused": False,
        "agent_invoked": False,
        "restored_latest_snapshot": False,
    }
    assert repo.saved_sessions == [SESSION_ID]
    assert client.created == 1
    assert client.closed


def test_connect_session_reuses_a_valid_existing_session_without_new_session():
    repo = FakeRepository({
        "id": PROJECT_ID,
        "user_id": USER_ID,
        "name": "Projet test",
        "status": "active",
        "opencode_session_id": SESSION_ID,
    })
    client = FakeOpenCode(existing_session={"id": SESSION_ID, "title": "Projet test"})
    service = OriaCodeWorkspaceService(repo, client_factory=lambda: client, snapshot_service=FakeSnapshotService())
    result = service.connect_session(USER_ID, PROJECT_ID)
    assert result["reused"] is True
    assert result["restored_latest_snapshot"] is False
    assert client.created == 0
    assert repo.saved_sessions == []


def test_connect_session_recreates_missing_session_and_persists_replacement():
    repo = FakeRepository({
        "id": PROJECT_ID,
        "user_id": USER_ID,
        "name": "Projet test",
        "status": "active",
        "opencode_session_id": "ses_old123",
    })
    client = FakeOpenCode(existing_session=OpenCodeRequestError("missing", status_code=404))
    service = OriaCodeWorkspaceService(repo, client_factory=lambda: client, snapshot_service=FakeSnapshotService())
    result = service.connect_session(USER_ID, PROJECT_ID)
    assert result["reused"] is False
    assert result["restored_latest_snapshot"] is False
    assert client.created == 1
    assert repo.saved_sessions == [SESSION_ID]


def test_connect_session_does_not_replace_session_on_non_404_failure():
    repo = FakeRepository({
        "id": PROJECT_ID,
        "user_id": USER_ID,
        "name": "Projet test",
        "status": "active",
        "opencode_session_id": "ses_old123",
    })
    client = FakeOpenCode(existing_session=OpenCodeRequestError("upstream", status_code=503))
    service = OriaCodeWorkspaceService(repo, client_factory=lambda: client, snapshot_service=FakeSnapshotService())
    with pytest.raises(HTTPException) as error:
        service.connect_session(USER_ID, PROJECT_ID)
    assert error.value.status_code == 502
    assert client.created == 0


def test_foreign_project_is_rejected_before_open_code_client_is_created():
    repo = FakeRepository()
    created = []
    service = OriaCodeWorkspaceService(repo, client_factory=lambda: created.append(True), snapshot_service=FakeSnapshotService())
    with pytest.raises(HTTPException) as error:
        service.connect_session("33333333-3333-4333-8333-333333333333", PROJECT_ID)
    assert error.value.status_code == 404
    assert created == []


def test_list_files_filters_secrets_caches_and_untrusted_paths():
    repo = FakeRepository()
    client = FakeOpenCode(files=[
        {"path": "src/app.ts", "type": "file", "size": 12},
        {"path": "src", "type": "directory"},
        {"path": ".env", "type": "file", "size": 90},
        {"path": "node_modules/pkg/index.js", "type": "file"},
        {"path": "../outside", "type": "file"},
    ])
    service = OriaCodeWorkspaceService(repo, client_factory=lambda: client, snapshot_service=FakeSnapshotService())
    result = service.list_files(USER_ID, PROJECT_ID)
    assert [item["path"] for item in result] == ["src", "src/app.ts"]
    assert result[0]["type"] == "directory"


def test_list_files_rejects_directory_traversal():
    service = OriaCodeWorkspaceService(FakeRepository(), client_factory=lambda: FakeOpenCode(), snapshot_service=FakeSnapshotService())
    with pytest.raises(HTTPException) as error:
        service.list_files(USER_ID, PROJECT_ID, "../../other")
    assert error.value.status_code == 422


def test_read_text_file_decodes_utf8_and_does_not_expose_secret_files():
    client = FakeOpenCode(content=b"export const ok = true;\n")
    service = OriaCodeWorkspaceService(FakeRepository(), client_factory=lambda: client, snapshot_service=FakeSnapshotService())
    result = service.read_text_file(USER_ID, PROJECT_ID, "src/app.ts")
    assert result["content"] == "export const ok = true;\n"
    with pytest.raises(HTTPException) as error:
        service.read_text_file(USER_ID, PROJECT_ID, ".env")
    assert error.value.status_code == 403
    assert ".env" not in client.read_calls


def test_read_text_file_rejects_binary_and_large_files():
    binary = OriaCodeWorkspaceService(FakeRepository(), client_factory=lambda: FakeOpenCode(content=b"\x00\x01"), snapshot_service=FakeSnapshotService())
    with pytest.raises(HTTPException) as error:
        binary.read_text_file(USER_ID, PROJECT_ID, "image.bin")
    assert error.value.status_code == 415

    large = OriaCodeWorkspaceService(
        FakeRepository(), client_factory=lambda: FakeOpenCode(content=b"a" * 20), snapshot_service=FakeSnapshotService(), max_text_bytes=10
    )
    with pytest.raises(HTTPException) as error:
        large.read_text_file(USER_ID, PROJECT_ID, "large.txt")
    assert error.value.status_code == 413


def test_file_download_returns_binary_metadata_and_rejects_secrets():
    client = FakeOpenCode(content=b"\x89PNG\r\n")
    service = OriaCodeWorkspaceService(FakeRepository(), client_factory=lambda: client, snapshot_service=FakeSnapshotService())
    item = service.download_file(USER_ID, PROJECT_ID, "images/logo.png")
    assert item["filename"] == "logo.png"
    assert item["media_type"] == "image/png"
    assert item["content"].startswith(b"\x89PNG")
    with pytest.raises(HTTPException) as error:
        service.download_file(USER_ID, PROJECT_ID, "secrets/private.key")
    assert error.value.status_code == 403


def test_download_respects_configured_size_limit():
    service = OriaCodeWorkspaceService(
        FakeRepository(), client_factory=lambda: FakeOpenCode(content=b"123456"), snapshot_service=FakeSnapshotService(), max_download_bytes=5
    )
    with pytest.raises(HTTPException) as error:
        service.download_file(USER_ID, PROJECT_ID, "data.bin")
    assert error.value.status_code == 413


def test_get_session_uses_open_code_session_but_checks_workspace_binding(tmp_path: Path):
    root = tmp_path / "workspaces"
    project = root / USER_ID / PROJECT_ID
    project.mkdir(parents=True)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/session/{SESSION_ID}"
        return httpx.Response(200, json={"data": {
            "id": SESSION_ID,
            "title": "test",
            "location": {"directory": str(project)},
        }})

    client = OriaCodeOpenCodeClient(
        base_url="http://opencode.internal:4096",
        password="test-secret",
        workspace_root=root,
        transport=httpx.MockTransport(handler),
    )
    try:
        assert client.get_session(USER_ID, PROJECT_ID, SESSION_ID)["id"] == SESSION_ID
    finally:
        client.close()


def test_get_session_rejects_session_attached_to_another_project(tmp_path: Path):
    root = tmp_path / "workspaces"
    (root / USER_ID / PROJECT_ID).mkdir(parents=True)
    other = root / USER_ID / "33333333-3333-4333-8333-333333333333"
    other.mkdir(parents=True)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": SESSION_ID, "location": {"directory": str(other)}})

    client = OriaCodeOpenCodeClient(
        base_url="http://opencode.internal:4096",
        password="test-secret",
        workspace_root=root,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(UnsafeWorkspacePathError):
            client.get_session(USER_ID, PROJECT_ID, SESSION_ID)
    finally:
        client.close()


def test_connect_session_restores_latest_snapshot_before_recreating_session(tmp_path: Path):
    repo = FakeRepository()
    snapshots = FakeSnapshotService(versions=[{"id": "44444444-4444-4444-8444-444444444444", "version_no": 3}])
    snapshots.root = tmp_path / "workspaces"
    snapshots.root.mkdir()
    client = FakeOpenCode()
    service = OriaCodeWorkspaceService(
        repo,
        client_factory=lambda: client,
        snapshot_service=snapshots,
    )
    result = service.connect_session(USER_ID, PROJECT_ID)
    assert result["restored_latest_snapshot"] is True
    assert snapshots.restored == [(USER_ID, PROJECT_ID, "44444444-4444-4444-8444-444444444444")]
    assert client.created == 1


def test_get_session_reports_missing_workspace_as_not_found_without_network(tmp_path: Path):
    root = tmp_path / "workspaces"
    root.mkdir()
    called = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request.url.path)
        return httpx.Response(200, json={"id": SESSION_ID})

    client = OriaCodeOpenCodeClient(
        base_url="http://opencode.internal:4096",
        password="test-secret",
        workspace_root=root,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(OpenCodeRequestError) as error:
            client.get_session(USER_ID, PROJECT_ID, SESSION_ID)
        assert error.value.status_code == 404
        assert called == []
    finally:
        client.close()
