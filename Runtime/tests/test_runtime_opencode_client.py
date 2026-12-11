from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx
import pytest

from oria_runtime.app import decode_opencode_log_item
from oria_runtime.opencode_client import OpenCodeClient, OpenCodeInterrupted
from oria_runtime.state import RuntimeState


def test_configure_workspace_registers_oria_provider_and_model(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".opencode").mkdir()
    existing = {"theme": "dark", "providers": {"local": {"name": "Local"}}}
    (workspace / ".opencode" / "opencode.json").write_text(
        json.dumps(existing), encoding="utf-8"
    )

    profile = {
        "id": "oria-developer",
        "name": "Oria Developer",
        "description": "Développement",
        "system_prompt": "Tu es l'agent Oria.",
    }
    agent_id = OpenCodeClient._configure_workspace(
        workspace, profile, "http://127.0.0.1:4097/v1", "temporary-local-key"
    )

    config = json.loads((workspace / ".opencode" / "opencode.json").read_text(encoding="utf-8"))
    assert config["theme"] == "dark"
    assert "local" in config["providers"]
    assert config["providers"]["oria"]["settings"]["baseURL"] == "http://127.0.0.1:4097/v1"
    assert config["providers"]["oria"]["env"] == ["ORIA_CODE_GATEWAY_API_KEY"]
    assert "apiKey" not in config["providers"]["oria"]["settings"]
    assert config["providers"]["oria"]["models"]["agent"]["modelID"] == "oria-agent"
    assert config["model"] == "oria/agent"
    assert config["default_agent"] == agent_id
    assert config["agents"][agent_id]["system"] == profile["system_prompt"]
    assert "temporary-local-key" not in json.dumps(config)


def test_reviewer_agent_is_read_only(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    profile = {
        "id": "oria-reviewer",
        "description": "Revue de code",
        "system_prompt": "Lecture uniquement.",
    }
    OpenCodeClient._configure_workspace(
        workspace, profile, "http://127.0.0.1:4097/v1", "local-key"
    )
    config = json.loads((workspace / ".opencode" / "opencode.json").read_text(encoding="utf-8"))
    permissions = config["agents"]["oria-reviewer"]["permissions"]
    assert permissions[0] == {"action": "*", "resource": "*", "effect": "deny"}
    assert not any(
        item["action"] in {"edit", "shell"} and item["effect"] == "allow"
        for item in permissions
    )


def test_submit_and_wait_does_not_send_prompt_after_cancellation(tmp_path: Path):
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.path)
        return httpx.Response(200, json={"data": []})

    client = OpenCodeClient(
        "http://127.0.0.1:4096", "password",
        transport=httpx.MockTransport(handler),
    )
    cancellation = threading.Event()
    cancellation.set()
    try:
        with pytest.raises(OpenCodeInterrupted):
            client.submit_and_wait(
                "session-1", tmp_path, "Crée une application",
                "task-1", 60, cancel_event=cancellation,
            )
        assert sent == []
    finally:
        client.close()


def test_submit_and_wait_returns_open_code_reply(tmp_path: Path):
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path.endswith("/prompt"):
            return httpx.Response(200, json={"data": {"id": "task-1"}})
        if request.url.path.endswith("/wait"):
            return httpx.Response(204)
        if request.url.path.endswith("/message"):
            return httpx.Response(200, json={"data": [{
                "info": {"role": "assistant"},
                "parts": [{"type": "text", "text": "Projet créé et tests exécutés."}],
            }]})
        return httpx.Response(404)

    client = OpenCodeClient(
        "http://127.0.0.1:4096", "password",
        transport=httpx.MockTransport(handler),
    )
    try:
        result = client.submit_and_wait(
            "session-1", tmp_path, "Crée une application",
            "task-1", 60,
        )
        assert result["ok"] is True
        assert "Projet créé" in result["summary"]
        assert result["session_id"] == "session-1"
        assert any(path.endswith("/prompt") for path in requests)
        assert any(path.endswith("/wait") for path in requests)
    finally:
        client.close()


def test_runtime_persists_opencode_session_and_event_cursor(tmp_path: Path):
    state = RuntimeState(tmp_path / "runtime-state.sqlite3")
    state.set_project_session("project-1", "session-1")
    state.set_session_cursor("project-1", "event-42")

    assert state.get_project_session("project-1") == "session-1"
    assert state.get_session_cursor("project-1") == "event-42"
    assert state.get_session_cursor("unknown-project") == "0"


def test_ensure_session_creates_workspace_scoped_oria_session(tmp_path: Path):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "POST" and request.url.path == "/api/session":
            return httpx.Response(200, json={"data": {"id": "ses_oria_123"}})
        if request.method == "POST" and request.url.path.endswith("/agent"):
            assert request.read()
            return httpx.Response(204)
        if request.method == "POST" and request.url.path.endswith("/model"):
            assert request.read()
            return httpx.Response(204)
        return httpx.Response(404, json={"error": "unexpected request"})

    workspace = tmp_path / "project"
    workspace.mkdir()
    profile = {
        "id": "oria-developer",
        "name": "Oria Developer",
        "description": "Développement",
        "system_prompt": "Tu es l'agent Oria.",
    }
    client = OpenCodeClient(
        "http://127.0.0.1:4096", "password",
        transport=httpx.MockTransport(handler),
    )
    try:
        session_id = client.ensure_session(
            "project-123", workspace, profile,
            "http://127.0.0.1:4097/v1", "local-gateway-key",
        )
        assert session_id == "ses_oria_123"
        create = next(request for request in requests if request.url.path == "/api/session")
        payload = json.loads(create.content)
        assert payload["location"]["directory"] == str(workspace.resolve())
        assert payload["agent"] == "oria-developer"
        assert payload["model"] == {"providerID": "oria", "id": "agent"}
        assert not create.url.query
    finally:
        client.close()


def test_interrupt_uses_resume_false(tmp_path: Path):
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"data": {"interrupted": True}})

    client = OpenCodeClient(
        "http://127.0.0.1:4096", "password",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert client.interrupt("ses_123", tmp_path) is True
        assert captured[0].url.path.endswith("/interrupt")
        assert captured[0].url.params.get("resume") == "false"
    finally:
        client.close()


def test_decode_opencode_durable_log_item_from_json_string():
    inner = {
        "id": "evt_01",
        "created": 1,
        "type": "session.tool.input.started",
        "durable": {"aggregateID": "ses_01", "seq": 42, "version": 1},
        "data": {
            "sessionID": "ses_01",
            "assistantMessageID": "msg_01",
            "id": "call_01",
            "name": "write",
        },
    }
    encoded = json.dumps(json.dumps(inner))
    decoded = decode_opencode_log_item(encoded)
    assert decoded == inner
    assert decoded["durable"]["seq"] == 42
    assert decoded["data"]["name"] == "write"


def test_decode_opencode_log_item_from_sse_envelope():
    inner = {
        "id": "evt_02",
        "created": 2,
        "type": "filesystem.changed",
        "data": {"file": "src/app.py", "event": "change"},
    }
    envelope = {"event": "filesystem.changed", "data": json.dumps(inner)}
    decoded = decode_opencode_log_item(json.dumps(envelope))
    assert decoded == inner
    assert decoded["data"]["file"] == "src/app.py"


def test_decode_opencode_log_item_rejects_malformed_or_non_object_data():
    assert decode_opencode_log_item("not-json") is None
    assert decode_opencode_log_item(json.dumps("not-an-event")) is None
    assert decode_opencode_log_item(json.dumps([1, 2, 3])) is None
