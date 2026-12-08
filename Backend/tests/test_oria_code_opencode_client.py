from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from app.services.oria_code_opencode_client import (
    OpenCodeNotConfiguredError,
    OpenCodeOperationDisabledError,
    OriaCodeOpenCodeClient,
    UnsafeWorkspacePathError,
    safe_relative_path,
)

USER_ID = "11111111-1111-4111-8111-111111111111"
PROJECT_ID = "22222222-2222-4222-8222-222222222222"
SESSION_ID = "ses_abc123"


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    root = tmp_path / "oria-code-workspaces"
    root.mkdir()
    return root


def make_client(root: Path, handler, **kwargs) -> OriaCodeOpenCodeClient:
    (root / USER_ID / PROJECT_ID).mkdir(parents=True, exist_ok=True)
    return OriaCodeOpenCodeClient(
        base_url="http://opencode.internal:4096",
        password="test-secret",
        workspace_root=root,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_safe_relative_path_rejects_absolute_and_traversal():
    assert safe_relative_path("src/app.ts") == "src/app.ts"
    assert safe_relative_path("", allow_empty=True) == ""
    for unsafe in ("../secret", "src/../../secret", "/etc/passwd", "C:/secret", "src\\..\\secret", "src//file.ts"):
        with pytest.raises(UnsafeWorkspacePathError):
            safe_relative_path(unsafe)


def test_workspace_is_derived_from_ids_and_cannot_escape_root(workspace_root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/info"
        return httpx.Response(200, json={"version": "2.0.0"})

    client = make_client(workspace_root, handler)
    try:
        assert client.health()["version"] == "2.0.0"
        with pytest.raises(UnsafeWorkspacePathError):
            client.list_files(USER_ID, "../../other-user")
    finally:
        client.close()


def test_create_session_does_not_send_prompt_or_model_call(workspace_root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/session"
        assert request.headers.get("authorization", "").startswith("Basic ")
        body = json.loads(request.content)
        expected_workspace = workspace_root / USER_ID / PROJECT_ID
        assert body["location"]["directory"] == str(expected_workspace)
        assert body["title"] == "Projet test"
        return httpx.Response(200, json={"id": SESSION_ID, "title": body["title"]})

    client = make_client(workspace_root, handler)
    try:
        result = client.create_session(USER_ID, PROJECT_ID, title="Projet test")
        assert result["id"] == SESSION_ID
    finally:
        client.close()




def test_create_session_unwraps_v2_data_envelope(workspace_root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/session"
        body = json.loads(request.content)
        expected_workspace = workspace_root / USER_ID / PROJECT_ID
        assert body["location"]["directory"] == str(expected_workspace)
        return httpx.Response(200, json={"data": {
            "id": SESSION_ID,
            "title": body["title"],
            "location": {"directory": str(expected_workspace)},
        }})

    client = make_client(workspace_root, handler)
    try:
        result = client.create_session(USER_ID, PROJECT_ID, title="Projet V2")
        assert result["id"] == SESSION_ID
        assert result["location"]["directory"] == str(workspace_root / USER_ID / PROJECT_ID)
    finally:
        client.close()


def test_list_files_filters_parent_and_sibling_entries(workspace_root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/fs/list"
        assert request.url.params.get("location[directory]") == str(workspace_root / USER_ID / PROJECT_ID)
        return httpx.Response(200, json={"entries": [
            {"name": "src", "path": "src", "type": "directory"},
            {"name": "app.ts", "path": "src/app.ts", "type": "file"},
            {"name": "outside", "path": "../outside", "type": "directory"},
            {"name": "absolute", "path": "/etc/passwd", "type": "file"},
            {"name": "link", "path": "src/link", "type": "symlink"},
        ]})

    client = make_client(workspace_root, handler)
    try:
        result = client.list_files(USER_ID, PROJECT_ID)
        assert [item["path"] for item in result] == ["src", "src/app.ts"]
    finally:
        client.close()


def test_list_files_unwraps_v2_data_envelope(workspace_root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/fs/list"
        return httpx.Response(200, json={"data": {"entries": [
            {"name": "index.html", "path": "index.html", "type": "file"},
        ]}})

    client = make_client(workspace_root, handler)
    try:
        result = client.list_files(USER_ID, PROJECT_ID)
        assert [item["path"] for item in result] == ["index.html"]
    finally:
        client.close()


def test_read_file_uses_relative_path_and_server_workspace(workspace_root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/fs/read/src/app.ts"
        assert request.url.params.get("location[directory]") == str(workspace_root / USER_ID / PROJECT_ID)
        return httpx.Response(200, content=b"export const ok = true;")

    client = make_client(workspace_root, handler)
    try:
        (workspace_root / USER_ID / PROJECT_ID / "src").mkdir(parents=True)
        assert client.read_file(USER_ID, PROJECT_ID, "src/app.ts").startswith(b"export")
        with pytest.raises(UnsafeWorkspacePathError):
            client.read_file(USER_ID, PROJECT_ID, "../../.env")
    finally:
        client.close()


def test_write_is_disabled_by_default_and_uses_raw_binary_body(workspace_root: Path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/api/experimental/fs/write"
        assert request.headers["content-type"].startswith("application/octet-stream")
        assert request.content == b"hello"
        assert request.url.params.get("path") == "src/new.txt"
        return httpx.Response(200, json={"path": "src/new.txt"})

    disabled = make_client(workspace_root, handler)
    try:
        with pytest.raises(OpenCodeOperationDisabledError):
            disabled.write_file(USER_ID, PROJECT_ID, "src/new.txt", "hello")
    finally:
        disabled.close()

    enabled = make_client(workspace_root, handler, write_enabled=True)
    try:
        result = enabled.write_file(USER_ID, PROJECT_ID, "src/new.txt", "hello")
        assert result["path"] == "src/new.txt"
    finally:
        enabled.close()


def test_write_rejects_existing_symlink_escape(workspace_root: Path, tmp_path: Path):
    project = workspace_root / USER_ID / PROJECT_ID
    project.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / "escape").symlink_to(outside, target_is_directory=True)

    client = make_client(workspace_root, lambda request: httpx.Response(200, json={}), write_enabled=True)
    try:
        with pytest.raises(UnsafeWorkspacePathError):
            client.write_file(USER_ID, PROJECT_ID, "escape/pwned.txt", "x")
    finally:
        client.close()


def test_shell_is_disabled_by_default_and_rejects_privileged_tokens(workspace_root: Path):
    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        if request.method == "GET":
            assert request.url.path == f"/api/session/{SESSION_ID}"
            return httpx.Response(200, json={"data": {
                "id": SESSION_ID,
                "location": {"directory": str(workspace_root / USER_ID / PROJECT_ID)},
            }})
        called = True
        assert request.method == "POST"
        assert request.url.path == "/api/shell"
        assert request.url.params.get("location[directory]") == str(
            workspace_root / USER_ID / PROJECT_ID
        )
        assert json.loads(request.content) == {"command": "npm test"}
        return httpx.Response(204)

    disabled = make_client(workspace_root, handler)
    try:
        with pytest.raises(OpenCodeOperationDisabledError):
            disabled.run_shell(USER_ID, PROJECT_ID, SESSION_ID, "npm test")
    finally:
        disabled.close()
    assert not called

    enabled = make_client(workspace_root, handler, shell_enabled=True)
    try:
        with pytest.raises(UnsafeWorkspacePathError):
            enabled.run_shell(USER_ID, PROJECT_ID, SESSION_ID, "sudo cat /etc/shadow")
        assert not called
        enabled.run_shell(USER_ID, PROJECT_ID, SESSION_ID, "npm test")
        assert called
    finally:
        enabled.close()


def test_open_code_auth_and_workspace_are_mandatory(workspace_root: Path):
    with pytest.raises(OpenCodeNotConfiguredError):
        OriaCodeOpenCodeClient(
            base_url="http://opencode.internal:4096",
            password="",
            workspace_root=workspace_root,
        )


def test_shell_refuses_session_bound_to_another_project(workspace_root: Path):
    request_methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        request_methods.append(request.method)
        if request.method == "GET":
            other_workspace = workspace_root / USER_ID / "33333333-3333-4333-8333-333333333333"
            other_workspace.mkdir(parents=True, exist_ok=True)
            return httpx.Response(200, json={"data": {
                "id": SESSION_ID,
                "location": {"directory": str(other_workspace)},
            }})
        return httpx.Response(204)

    client = make_client(workspace_root, handler, shell_enabled=True)
    try:
        with pytest.raises(UnsafeWorkspacePathError):
            client.run_shell(USER_ID, PROJECT_ID, SESSION_ID, "npm test")
        assert request_methods == ["GET"]
    finally:
        client.close()


def test_workspace_creation_rejects_owner_symlink(workspace_root: Path, tmp_path: Path):
    outside = tmp_path / "outside-owner"
    outside.mkdir()
    (workspace_root / USER_ID).symlink_to(outside, target_is_directory=True)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": SESSION_ID})

    client = OriaCodeOpenCodeClient(
        base_url="http://opencode.internal:4096",
        password="test-secret",
        workspace_root=workspace_root,
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(UnsafeWorkspacePathError):
            client.create_session(USER_ID, PROJECT_ID)
        assert list(outside.iterdir()) == []
    finally:
        client.close()
