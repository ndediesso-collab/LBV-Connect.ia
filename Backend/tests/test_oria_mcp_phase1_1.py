from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx2
import pytest

from app.services import oria_mcp_service as mcp_service
from app.services import oria_universal_plugin_executor as universal


def _dns_public(_host, _port, **_kwargs):
    return [(0, 0, 0, "", ("142.250.72.14", 443))]


def _tool(name: str, *, read_only: bool = True):
    return {
        "name": name,
        "title": name,
        "description": "Read-only candidate",
        "read_only": read_only,
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    }


def test_custom_host_exact_allowlist_is_supported(monkeypatch):
    monkeypatch.setenv("ORIA_MCP_ALLOWED_HOSTS", "crm.example.org")
    monkeypatch.setattr(mcp_service.socket, "getaddrinfo", _dns_public)
    url = "https://crm.example.org/mcp"
    assert mcp_service.validate_server_url(url) == url


def test_custom_host_wildcard_matches_only_subdomains(monkeypatch):
    monkeypatch.setenv("ORIA_MCP_ALLOWED_HOSTS", "*.mcp.example.org")
    monkeypatch.setattr(mcp_service.socket, "getaddrinfo", _dns_public)
    assert mcp_service.validate_server_url("https://api.eu.mcp.example.org/mcp", resolve_dns=False)
    with pytest.raises(ValueError, match="pas autorisé"):
        mcp_service.validate_server_url("https://mcp.example.org/mcp", resolve_dns=False)


def test_custom_host_wildcard_rejects_invalid_suffix(monkeypatch):
    monkeypatch.setenv("ORIA_MCP_ALLOWED_HOSTS", "*.com,*.co.uk,*.internal,*.mcp.example.org,crm.example.org")
    assert "*.com" not in mcp_service._allowed_hosts()
    assert "*.internal" not in mcp_service._allowed_hosts()
    assert "*.co.uk" not in mcp_service._allowed_hosts()
    assert "*.mcp.example.org" in mcp_service._allowed_hosts()
    assert "crm.example.org" in mcp_service._allowed_hosts()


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


def test_tool_approvals_only_include_discovered_read_only_tools():
    candidates = [_tool("search_files"), _tool("delete_file", read_only=False)]
    approved = mcp_service._validated_tool_approvals(candidates, ["search_files"])
    assert approved == ["search_files"]
    assert mcp_service._filter_approved_tools(candidates, approved) == [candidates[0]]

    with pytest.raises(ValueError, match="lecture seule"):
        mcp_service._validated_tool_approvals(candidates, ["delete_file"])
    with pytest.raises(ValueError, match="n'existe pas"):
        mcp_service._validated_tool_approvals(candidates, ["unknown_tool"])
    with pytest.raises(ValueError, match="doublons"):
        mcp_service._validated_tool_approvals(candidates, ["search_files", "search_files"])
    assert mcp_service._validated_tool_approvals(candidates, []) == []


def test_execute_tool_rejects_unapproved_tool_before_network(monkeypatch):
    monkeypatch.setattr(
        mcp_service,
        "_connection_row",
        lambda user_id, connection_id: {
            "id": connection_id,
            "user_id": user_id,
            "status": "connected",
            "approved_tools": [],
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


def test_phase_1_1_approval_endpoint_is_declared_in_openapi():
    # Mount only the Plugins router: importing app.main pulls every unrelated
    # application dependency into this focused MCP contract test.
    from fastapi import FastAPI
    from app.route.oria_plugins import router as plugins_router

    test_app = FastAPI()
    test_app.include_router(plugins_router, prefix="/plugins")
    schema = test_app.openapi()
    assert "put" in schema["paths"]["/plugins/mcp/connections/{connection_id}/tools/approvals"]


def test_executor_publishes_only_explicitly_approved_tools(monkeypatch):
    connection = {
        "id": "connection-1",
        "name": "Mon CRM",
        "slug": "mon-crm",
        "status": "connected",
        "approved_tools": ["search_files"],
        "tools": [_tool("search_files"), _tool("list_contacts")],
    }
    monkeypatch.setattr(mcp_service, "list_connections", lambda user_id: [connection])
    # Parent executor's legacy provider loader is kept isolated in unit tests.
    from app.services import oria_plugin_tools as legacy_tools
    monkeypatch.setattr(legacy_tools.plugins, "list_connections", lambda user_id: [])

    executor = universal.OriaPluginToolExecutor("user-1")
    definitions = executor.tools_for_message("Recherche des fichiers dans Mon CRM")
    assert [item["name"] for item in definitions] == ["mcp_mon_crm_search_files"]
