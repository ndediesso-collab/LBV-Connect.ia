from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import oria_mcp_service as mcp_service


def _dns_public(_host, _port, **_kwargs):
    return [(0, 0, 0, "", ("142.250.72.14", 443))]


def test_validate_url_accepts_registered_official_mcp_endpoint(monkeypatch):
    monkeypatch.setattr(mcp_service.socket, "getaddrinfo", _dns_public)
    url = "https://drivemcp.googleapis.com/mcp/v1"
    assert mcp_service.validate_server_url(url) == url


def test_validate_url_accepts_custom_public_https_domain_without_admin_allowlist(monkeypatch):
    monkeypatch.setattr(mcp_service.socket, "getaddrinfo", _dns_public)
    with pytest.raises(ValueError, match="HTTPS"):
        mcp_service.validate_server_url("http://custom.example.org/mcp")
    url = "https://custom.example.org/mcp"
    assert mcp_service.validate_server_url(url) == url


def test_validate_url_rejects_url_credentials_query_fragment_nonstandard_port_and_ip_literal():
    candidates = [
        "https://user:pass@api.githubcopilot.com/mcp/",
        "https://api.githubcopilot.com/mcp/?token=abc",
        "https://api.githubcopilot.com/mcp/#fragment",
        "https://api.githubcopilot.com:444/mcp/",
        "https://8.8.8.8/mcp",
    ]
    for candidate in candidates:
        with pytest.raises(ValueError):
            mcp_service.validate_server_url(candidate, resolve_dns=False)


def test_validate_url_rejects_private_dns_resolution_for_official_and_custom_hosts(monkeypatch):
    monkeypatch.setattr(
        mcp_service.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [(0, 0, 0, "", ("127.0.0.1", 443))],
    )
    for url in (
        "https://api.githubcopilot.com/mcp/",
        "https://custom.example.org/mcp",
    ):
        with pytest.raises(mcp_service.OriaMCPError, match="privée ou réservée"):
            mcp_service.validate_server_url(url)


def test_slug_is_normalized_and_bounded():
    assert mcp_service._slug("Google Drive - Work") == "google-drive-work"
    normalized = mcp_service._slug("../localhost")
    assert normalized == "localhost"
    assert "/" not in normalized and ".." not in normalized


def test_tool_metadata_exposes_reads_writes_sensitive_and_unknown_risks():
    safe = SimpleNamespace(
        name="search_files",
        title="Search files",
        description="Search only",
        input_schema={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        annotations={"readOnlyHint": True},
    )
    unannotated = SimpleNamespace(**{**safe.__dict__, "annotations": {}})
    create = SimpleNamespace(**{**safe.__dict__, "name": "create_file", "annotations": {}})
    mutating = SimpleNamespace(**{**safe.__dict__, "name": "delete_file", "annotations": {}})
    camel_mutating = SimpleNamespace(**{**safe.__dict__, "name": "deleteFile", "annotations": {}})
    destructive = SimpleNamespace(**{**safe.__dict__, "annotations": {"readOnlyHint": True, "destructiveHint": True}})

    assert mcp_service._tool_metadata(safe)["risk"] == "read"
    assert mcp_service._tool_metadata(unannotated)["risk"] == "unknown"
    assert mcp_service._tool_metadata(create)["risk"] == "write"
    assert mcp_service._tool_metadata(mutating)["risk"] == "sensitive"
    assert mcp_service._tool_metadata(camel_mutating)["risk"] == "sensitive"
    assert mcp_service._tool_metadata(destructive)["risk"] == "sensitive"


def test_schema_sanitizer_keeps_constraints_and_disallows_extra_properties():
    schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 2, "maxLength": 40},
            "limit": {"type": "integer", "minimum": 1, "maximum": 10},
        },
        "required": ["query"],
        "additionalProperties": True,
    }
    clean = mcp_service._sanitize_schema(schema)
    assert clean["additionalProperties"] is False
    assert clean["properties"]["query"]["minLength"] == 2
    assert clean["properties"]["limit"]["maximum"] == 10


def test_schema_sanitizer_rejects_unsupported_constraints_instead_of_dropping_them():
    with pytest.raises(mcp_service.OriaMCPError, match="contraintes non prises"):
        mcp_service._sanitize_schema({
            "type": "object",
            "properties": {"value": {"$ref": "#/definitions/Value"}},
        })


def test_catalog_contains_official_read_only_google_workspace_and_github_connectors():
    catalog = mcp_service.catalog()
    assert catalog
    assert all(item["server_url"].startswith("https://") for item in catalog)
    assert all(mcp_service.validate_server_url(item["server_url"], resolve_dns=False) for item in catalog)
    catalog_ids = {item["id"] for item in catalog}
    assert {
        "github",
        "google_gmail",
        "google_drive",
        "google_docs",
        "google_sheets",
        "google_slides",
        "google_calendar",
        "google_chat",
        "google_tasks",
        "google_people",
    } <= catalog_ids


def test_custom_mcp_servers_only_allow_no_auth_or_bearer():
    mcp_service._validate_auth_for_host("custom.example.org", "none")
    mcp_service._validate_auth_for_host("custom.example.org", "bearer")
    with pytest.raises(ValueError, match="Bearer ou aucune"):
        mcp_service._validate_auth_for_host("custom.example.org", "google_oauth")
