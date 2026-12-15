from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx2
import pytest

from app.services import oria_mcp_service as mcp_service
from app.services import oria_universal_plugin_executor as universal


def _dns_public(_host, _port, **_kwargs):
    return [(0, 0, 0, "", ("142.250.72.14", 443))]


def _tool(name: str, *, read_only: bool = True, risk: str | None = None):
    inferred = "read" if read_only else (
        "write" if name.startswith(("create_", "update_", "edit_")) else "sensitive"
    )
    return {
        "name": name,
        "title": name,
        "description": "MCP tool",
        "read_only": read_only,
        "risk": risk or inferred,
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    }


def test_custom_public_host_is_supported_without_admin_allowlist(monkeypatch):
    monkeypatch.setattr(mcp_service.socket, "getaddrinfo", _dns_public)
    url = "https://crm.example.org/mcp"
    assert mcp_service.validate_server_url(url) == url


def test_custom_public_host_accepts_nested_subdomains_and_apex_domains(monkeypatch):
    monkeypatch.setattr(mcp_service.socket, "getaddrinfo", _dns_public)
    assert mcp_service.validate_server_url("https://api.eu.mcp.example.org/mcp", resolve_dns=False)
    assert mcp_service.validate_server_url("https://mcp.example.org/mcp", resolve_dns=False)


def test_custom_host_still_requires_a_valid_dns_name():
    assert mcp_service._normalize_dns_name("localhost") is None
    assert mcp_service._normalize_dns_name("bad..example.org") is None
    assert mcp_service._normalize_dns_name("https://example.org") is None


def test_dns_pin_resolves_public_ip_and_rejects_mixed_public_private(monkeypatch):
    monkeypatch.setattr(mcp_service.socket, "getaddrinfo", _dns_public)
    assert mcp_service._resolve_public_ip("mcp.example.org") == "142.250.72.14"

    monkeypatch.setattr(
        mcp_service.socket,
        "getaddrinfo",
        lambda *_a, **_k: [
            (0, 0, 0, "", ("142.250.72.14", 443)),
            (0, 0, 0, "", ("127.0.0.1", 443)),
        ],
    )
    with pytest.raises(mcp_service.OriaMCPError, match="privée ou réservée"):
        mcp_service._resolve_public_ip("mcp.example.org")


def test_dns_pin_rejects_private_ipv4_mapped_ipv6(monkeypatch):
    monkeypatch.setattr(
        mcp_service.socket,
        "getaddrinfo",
        lambda *_a, **_k: [(0, 0, 0, "", ("::ffff:127.0.0.1", 443, 0, 0))],
    )
    with pytest.raises(mcp_service.OriaMCPError, match="privée ou réservée"):
        mcp_service._resolve_public_ip("mcp.example.org")


def test_validate_url_rejects_multi_encoded_path_traversal():
    url = "https://api.githubcopilot.com/mcp/%252e%252e/private"
    with pytest.raises(ValueError, match="Chemin"):
        mcp_service.validate_server_url(url, resolve_dns=False)


def test_http_request_is_pinned_but_host_and_tls_sni_are_preserved():
    request = httpx2.Request("POST", "https://mcp.example.org/mcp/v1")
    mcp_service._pin_httpx_request(
        request, hostname="mcp.example.org", pinned_ip="142.250.72.14"
    )
    assert request.url.host == "142.250.72.14"
    assert request.headers["host"] == "mcp.example.org"
    assert request.extensions["sni_hostname"] == "mcp.example.org"


def test_http_request_pin_rejects_non_https_or_nonstandard_port():
    for url in (
        "http://mcp.example.org/mcp",
        "https://mcp.example.org:8443/mcp",
    ):
        request = httpx2.Request("POST", url)
        with pytest.raises(mcp_service.OriaMCPError, match="HTTPS/443"):
            mcp_service._pin_httpx_request(
                request, hostname="mcp.example.org", pinned_ip="142.250.72.14"
            )


def test_pinned_http_hooks_restore_original_url_for_same_origin_redirect_checks():
    request = httpx2.Request("POST", "https://mcp.example.org/mcp")
    hooks = mcp_service._pinned_request_hooks("mcp.example.org", "142.250.72.14")
    asyncio.run(hooks["request"][0](request))
    assert request.url.host == "142.250.72.14"

    response = SimpleNamespace(request=request)
    asyncio.run(hooks["response"][0](response))
    assert response.request.url.host == "mcp.example.org"


def test_http_request_pin_rejects_cross_host_redirect_or_request():
    request = httpx2.Request("POST", "https://attacker.example/mcp")
    with pytest.raises(mcp_service.OriaMCPError, match="domaine différent"):
        mcp_service._pin_httpx_request(
            request, hostname="mcp.example.org", pinned_ip="142.250.72.14"
        )


def test_read_action_and_direct_tool_approvals_are_separate():
    candidates = [
        _tool("search_files"),
        _tool("update_file", read_only=False, risk="write"),
        _tool("delete_file", read_only=False, risk="sensitive"),
        _tool("custom_operation", read_only=False, risk="unknown"),
    ]
    reads = mcp_service._validated_tool_approvals(candidates, ["search_files"])
    actions = mcp_service._validated_action_tool_approvals(
        candidates, ["update_file", "delete_file", "custom_operation"]
    )
    direct = mcp_service._validated_direct_action_tools(candidates, actions, ["update_file"])
    approved = mcp_service._filter_approved_tools(candidates, reads, actions, direct)

    assert reads == ["search_files"]
    assert actions == ["custom_operation", "delete_file", "update_file"]
    assert direct == ["update_file"]
    assert [item["name"] for item in approved] == [
        "search_files", "update_file", "delete_file", "custom_operation"
    ]
    assert next(item for item in approved if item["name"] == "update_file")["direct"] is True
    assert next(item for item in approved if item["name"] == "delete_file")["direct"] is False

    with pytest.raises(ValueError, match="lecture"):
        mcp_service._validated_tool_approvals(candidates, ["delete_file"])
    with pytest.raises(ValueError, match="actions directes"):
        mcp_service._validated_direct_action_tools(candidates, actions, ["delete_file"])
    with pytest.raises(ValueError, match="doit d'abord être autorisée"):
        mcp_service._validated_direct_action_tools(candidates, [], ["update_file"])
    with pytest.raises(ValueError, match="doublons"):
        mcp_service._validated_tool_approvals(candidates, ["search_files", "search_files"])


def test_execute_tool_rejects_unapproved_tool_before_network(monkeypatch):
    monkeypatch.setattr(
        mcp_service,
        "_connection_row",
        lambda user_id, connection_id: {
            "id": connection_id,
            "user_id": user_id,
            "status": "connected",
            "approved_tools": [],
            "approved_action_tools": [],
            "direct_action_tools": [],
            "tool_cache": [
                {
                    "name": "search_files",
                    "risk": "read",
                    "read_only": True,
                    "input_schema": {"type": "object", "properties": {}},
                }
            ],
        },
    )
    monkeypatch.setattr(
        mcp_service,
        "validate_server_url",
        lambda *args, **kwargs: pytest.fail("Le réseau ne doit pas être appelé"),
    )
    with pytest.raises(mcp_service.OriaMCPError, match="pas été approuvé"):
        mcp_service.execute_tool_sync(
            user_id="user-1",
            connection_id="connection-1",
            tool_name="search_files",
            arguments={},
        )


def test_validate_tool_invocation_requires_action_and_direct_grants(monkeypatch):
    connection = {
        "id": "connection-1",
        "user_id": "user-1",
        "status": "connected",
        "approved_tools": ["search_files"],
        "approved_action_tools": ["create_file", "delete_file"],
        "direct_action_tools": ["create_file"],
        "tool_cache": [
            _tool("search_files", risk="read"),
            _tool("create_file", read_only=False, risk="write"),
            _tool("delete_file", read_only=False, risk="sensitive"),
        ],
    }
    monkeypatch.setattr(
        mcp_service, "_connection_row",
        lambda user_id, connection_id: connection,
    )

    _row, definition = mcp_service.validate_tool_invocation(
        user_id="user-1",
        connection_id="connection-1",
        tool_name="create_file",
        arguments={},
        direct_action=True,
    )
    assert definition["risk"] == "write"

    with pytest.raises(mcp_service.OriaMCPError, match="directe n'est pas autorisée"):
        mcp_service.validate_tool_invocation(
            user_id="user-1",
            connection_id="connection-1",
            tool_name="delete_file",
            arguments={},
            direct_action=True,
        )


def test_validate_tool_invocation_blocks_unapproved_action_before_network(monkeypatch):
    connection = {
        "id": "connection-1",
        "user_id": "user-1",
        "status": "connected",
        "approved_tools": [],
        "approved_action_tools": [],
        "direct_action_tools": [],
        "tool_cache": [_tool("create_file", read_only=False, risk="write")],
    }
    monkeypatch.setattr(
        mcp_service, "_connection_row",
        lambda user_id, connection_id: connection,
    )
    monkeypatch.setattr(
        mcp_service, "validate_server_url",
        lambda *args, **kwargs: pytest.fail("Le réseau ne doit pas être appelé"),
    )
    with pytest.raises(mcp_service.OriaMCPError, match="outil d'action n'a pas été approuvé"):
        mcp_service.execute_tool_sync(
            user_id="user-1",
            connection_id="connection-1",
            tool_name="create_file",
            arguments={},
            direct_action=True,
        )


def test_phase_1_1_approval_endpoint_is_declared_in_openapi():
    # Mount only the Plugins router: importing app.main pulls every unrelated
    # application dependency into this focused MCP contract test.
    from fastapi import FastAPI
    from app.route.oria_plugins import router as plugins_router

    test_app = FastAPI()
    test_app.include_router(plugins_router)
    schema = test_app.openapi()
    assert "put" in schema["paths"]["/plugins/mcp/connections/{connection_id}/tools/approvals"]


def test_executor_publishes_only_explicitly_approved_tools(monkeypatch):
    connection = {
        "id": "connection-1",
        "name": "Mon CRM",
        "slug": "mon-crm",
        "status": "connected",
        "approved_tools": ["search_files"],
        "approved_action_tools": [],
        "direct_action_tools": [],
        "tools": [
            {**_tool("search_files"), "approved": True},
            {**_tool("list_contacts"), "approved": False},
        ],
    }
    monkeypatch.setattr(mcp_service, "list_connections", lambda user_id: [connection])
    # Parent executor's legacy provider loader is kept isolated in unit tests.
    from app.services import oria_plugin_tools as legacy_tools
    monkeypatch.setattr(legacy_tools.plugins, "list_connections", lambda user_id: [])

    executor = universal.OriaPluginToolExecutor("user-1")
    definitions = executor.tools_for_message("Recherche des fichiers dans Mon CRM")
    assert [item["name"] for item in definitions] == ["mcp_mon_crm_search_files"]
