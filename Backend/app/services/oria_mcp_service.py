from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.core.supabase import supabase
from app.services import oria_plugins_service as legacy_plugins

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 30.0
READ_TIMEOUT_SECONDS = 300.0
MAX_TOOL_PAGES = 5
MAX_TOOLS_PER_SERVER = 60
MAX_SCHEMA_BYTES = 24_000
MAX_RESULT_CHARS = 24_000
MAX_TOOL_ARGUMENT_BYTES = 12_000
MAX_CONNECTIONS_PER_USER = 30

# Official endpoints carry provider-specific authentication rules. Custom public
# HTTPS endpoints may use no auth or Bearer after the same SSRF/TLS validation.
OFFICIAL_MCP_HOSTS: dict[str, dict[str, str]] = {
    "api.githubcopilot.com": {"vendor": "github", "auth": "github_oauth,bearer"},
    "gmailmcp.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
    "drivemcp.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
    "docsmcp.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
    "sheetsmcp.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
    "slidesmcp.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
    "calendarmcp.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
    "chatmcp.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
    "tasksmcp.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
    "people.googleapis.com": {"vendor": "google", "auth": "google_oauth,bearer"},
}

CATALOG: list[dict[str, Any]] = [
    {
        "id": "github",
        "name": "GitHub",
        "slug": "github",
        "server_url": "https://api.githubcopilot.com/mcp/",
        "auth_type": "github_oauth",
        "description": "Dépôts, code, branches, pull requests et issues GitHub.",
        "vendor": "GitHub",
    },
    {
        "id": "google_drive",
        "name": "Google Drive",
        "slug": "google-drive",
        "server_url": "https://drivemcp.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Recherche et lecture de fichiers Google Drive.",
        "vendor": "Google",
    },
    {
        "id": "google_gmail",
        "name": "Google Gmail MCP",
        "slug": "google-gmail",
        "server_url": "https://gmailmcp.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Accès aux outils Gmail exposés par Google.",
        "vendor": "Google",
    },
    {
        "id": "google_calendar",
        "name": "Google Calendar",
        "slug": "google-calendar",
        "server_url": "https://calendarmcp.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Consultation du calendrier Google.",
        "vendor": "Google",
    },
    {
        "id": "google_docs",
        "name": "Google Docs",
        "slug": "google-docs",
        "server_url": "https://docsmcp.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Accès aux outils Google Docs exposés par Google.",
        "vendor": "Google",
    },
    {
        "id": "google_sheets",
        "name": "Google Sheets",
        "slug": "google-sheets",
        "server_url": "https://sheetsmcp.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Recherche et lecture de feuilles Google Sheets.",
        "vendor": "Google",
    },
    {
        "id": "google_slides",
        "name": "Google Slides",
        "slug": "google-slides",
        "server_url": "https://slidesmcp.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Recherche et lecture de présentations Google Slides.",
        "vendor": "Google",
    },
    {
        "id": "google_chat",
        "name": "Google Chat",
        "slug": "google-chat",
        "server_url": "https://chatmcp.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Recherche et lecture de conversations Google Chat.",
        "vendor": "Google",
    },
    {
        "id": "google_tasks",
        "name": "Google Tasks",
        "slug": "google-tasks",
        "server_url": "https://tasksmcp.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Consultation des listes et tâches Google.",
        "vendor": "Google",
    },
    {
        "id": "google_people",
        "name": "Google Contacts",
        "slug": "google-contacts",
        "server_url": "https://people.googleapis.com/mcp/v1",
        "auth_type": "google_oauth",
        "description": "Recherche et lecture des contacts Google.",
        "vendor": "Google",
    },
]

_MUTATING_TOOL_NAME = re.compile(
    r"(?:^|[_-])(create|add|append|update|edit|modify|delete|remove|write|insert|"
    r"drop|alter|truncate|send|reply|post|put|patch|upload|download_to|deploy|"
    r"run|execute|trigger|close|archive|trash|move|rename|share|invite|"
    r"commit|merge|push|publish|submit|cancel|restore|grant|revoke)(?:$|[_-])",
    re.IGNORECASE,
)
_HIGH_IMPACT_TOOL_NAME = re.compile(
    r"(?:^|[_-])(delete|remove|drop|destroy|purge|wipe|truncate|reset|revoke|"
    r"terminate|cancel|send|deploy|merge|publish|execute|run|shell|command|"
    r"grant|share|invite)(?:$|[_-])",
    re.IGNORECASE,
)
_WRITE_TOOL_NAME = re.compile(
    r"(?:^|[_-])(create|add|append|update|edit|modify|write|insert|alter|"
    r"put|patch|upload|move|rename|archive|close|submit|commit|push)(?:$|[_-])",
    re.IGNORECASE,
)
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$")


class OriaMCPError(RuntimeError):
    """Safe, user-displayable MCP error."""


class OriaMCPOutcomeUncertain(OriaMCPError):
    """The remote server may have processed the tool before the connection failed."""


def _obj_get(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _json_safe(value: Any, *, depth: int = 0) -> Any:
    if depth > 8:
        return "[nested value omitted]"
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {
            str(key)[:120]: _json_safe(item, depth=depth + 1)
            for key, item in list(value.items())[:100]
        }
    if isinstance(value, (list, tuple)):
        return [_json_safe(item, depth=depth + 1) for item in value[:100]]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _json_safe(model_dump(mode="json", by_alias=True), depth=depth + 1)
        except Exception:
            pass
    return str(value)[:1000]


def _sanitize_schema(schema: Any, *, depth: int = 0, root: bool = True) -> dict[str, Any]:
    """Keep a bounded JSON-Schema subset accepted by both chat providers."""
    if depth > 8 or not isinstance(schema, Mapping):
        raise OriaMCPError("Le schéma d'un outil MCP n'est pas exploitable.")
    allowed = {
        "type", "properties", "required", "items", "enum", "const", "description",
        "additionalProperties", "anyOf", "oneOf", "allOf", "not", "minLength",
        "maxLength", "pattern", "minimum", "maximum", "exclusiveMinimum",
        "exclusiveMaximum", "minItems", "maxItems", "uniqueItems", "format", "default",
        "title", "$schema", "$id", "$comment", "examples", "deprecated",
    }
    unsupported = set(schema) - allowed
    if unsupported:
        # Never silently discard constraints such as $ref/conditionals: that
        # would cause the model and local validator to disagree about args.
        raise OriaMCPError("Le schéma d'un outil MCP contient des contraintes non prises en charge.")
    result: dict[str, Any] = {}
    for key, value in schema.items():
        if key in {"title", "$schema", "$id", "$comment", "examples", "deprecated"}:
            continue  # display/dialect metadata; not an execution constraint
        if key == "properties":
            if not isinstance(value, Mapping) or len(value) > 40:
                raise OriaMCPError("Le schéma d'un outil MCP est trop complexe.")
            result[key] = {
                str(name)[:100]: _sanitize_schema(prop, depth=depth + 1, root=False)
                for name, prop in value.items()
            }
        elif key in {"items", "not"}:
            result[key] = _sanitize_schema(value, depth=depth + 1, root=False)
        elif key in {"anyOf", "oneOf", "allOf"}:
            if not isinstance(value, list) or not value or len(value) > 12:
                raise OriaMCPError("Composition de schéma MCP invalide.")
            result[key] = [_sanitize_schema(item, depth=depth + 1, root=False) for item in value]
        elif key == "required":
            if not isinstance(value, list):
                raise OriaMCPError("Liste required invalide dans un outil MCP.")
            result[key] = [str(item)[:100] for item in value[:40]]
        elif key == "enum":
            if not isinstance(value, list) or len(value) > 100:
                raise OriaMCPError("Enum invalide dans un outil MCP.")
            result[key] = [_json_safe(item) for item in value]
        elif key == "const":
            result[key] = _json_safe(value)
        elif key == "description":
            result[key] = str(value)[:1200]
        elif key == "default":
            result[key] = _json_safe(value)
        elif key == "additionalProperties":
            # Third-party tools may allow arbitrary properties. Oria fails
            # closed rather than expose unbounded model-controlled arguments.
            if value not in (False, True):
                raise OriaMCPError("additionalProperties complexe non pris en charge.")
            result[key] = False
        elif key == "type":
            supported_types = {"object", "array", "string", "integer", "number", "boolean", "null"}
            if isinstance(value, list):
                filtered = [str(x) for x in value if str(x) in supported_types]
                if len(filtered) != len(value):
                    raise OriaMCPError("Type JSON Schema MCP non pris en charge.")
                result[key] = filtered
            elif str(value) in supported_types:
                result[key] = str(value)
            else:
                raise OriaMCPError("Type JSON Schema MCP non pris en charge.")
        elif key == "pattern":
            result[key] = str(value)[:500]
        elif key == "format":
            result[key] = str(value)[:80]
        elif key == "uniqueItems":
            result[key] = bool(value)
        elif key in {"minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems"}:
            if type(value) not in (int, float):
                raise OriaMCPError("Contrainte numérique invalide dans un schéma MCP.")
            result[key] = value
    if root:
        root_type = result.get("type", "object")
        if root_type != "object" and root_type != ["object"]:
            raise OriaMCPError("L'outil MCP ne fournit pas un schéma objet valide.")
        result.setdefault("type", "object")
        result.setdefault("properties", {})
        result.setdefault("required", [])
        result["additionalProperties"] = False
    elif result.get("type") == "object" or "properties" in result:
        result["additionalProperties"] = False
    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_SCHEMA_BYTES:
        raise OriaMCPError("Le schéma d'un outil MCP dépasse la limite autorisée.")
    return result


def _tool_annotations(tool: Any) -> dict[str, Any]:
    annotations = _obj_get(tool, "annotations")
    if annotations is None:
        return {}
    return _json_safe(annotations) if isinstance(annotations, Mapping) else _json_safe(annotations)


def _tool_risk(tool: Any) -> str:
    """Classify tools conservatively; server annotations are advisory only."""
    annotations = _tool_annotations(tool)
    read_hint = annotations.get("readOnlyHint", annotations.get("read_only_hint"))
    destructive_hint = annotations.get("destructiveHint", annotations.get("destructive_hint"))
    name = str(_obj_get(tool, "name", "") or "")
    normalized_name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    if destructive_hint is True or _HIGH_IMPACT_TOOL_NAME.search(normalized_name):
        return "sensitive"
    if read_hint is True and not _MUTATING_TOOL_NAME.search(normalized_name):
        return "read"
    if _WRITE_TOOL_NAME.search(normalized_name):
        return "write"
    return "unknown"


def _read_only_hint(tool: Any) -> bool:
    return _tool_risk(tool) == "read"


def _slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9-]+", "-", str(value or "").strip().lower()).strip("-")
    value = re.sub(r"-+", "-", value)[:48].strip("-")
    if not value or not _SLUG_RE.fullmatch(value):
        raise ValueError("Identifiant de connexion MCP invalide.")
    return value


_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def _normalize_dns_name(value: str) -> str | None:
    try:
        host = str(value or "").strip().encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError:
        return None
    if not host or len(host) > 253:
        return None
    labels = host.split(".")
    if len(labels) < 2 or any(not _DNS_LABEL_RE.fullmatch(label) for label in labels):
        return None
    return host


def _resolve_public_ip(host: str) -> str:
    """Resolve once, reject the entire answer if any IP is non-public, and return a pin."""
    try:
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise OriaMCPError("Le domaine du serveur MCP ne peut pas être résolu.") from exc
    addresses = {record[4][0].split("%", 1)[0] for record in records if record and record[4]}
    if not addresses:
        raise OriaMCPError("Le domaine du serveur MCP ne retourne aucune adresse IP.")
    parsed_addresses = []
    for raw_ip in addresses:
        try:
            ip = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise OriaMCPError("Adresse réseau invalide pour le serveur MCP.") from exc
        # Normalize IPv4-mapped IPv6 answers before the public-address check.
        # This prevents a private IPv4 destination from hiding inside ::ffff:... .
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise OriaMCPError("Le serveur MCP résout vers une adresse réseau privée ou réservée.")
        parsed_addresses.append(ip)
    # Prefer IPv4 for broad hosting compatibility; the chosen address is then
    # used directly by the HTTP request, so DNS is not queried a second time.
    parsed_addresses.sort(key=lambda ip: (ip.version != 4, int(ip)))
    return parsed_addresses[0].compressed


def validate_server_url(server_url: str, *, resolve_dns: bool = True) -> str:
    if not isinstance(server_url, str) or len(server_url) > 1000:
        raise ValueError("URL du serveur MCP invalide.")
    try:
        parsed = urlsplit(server_url.strip())
        port = parsed.port
    except ValueError as exc:
        raise ValueError("URL du serveur MCP invalide.") from exc
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("Les serveurs MCP doivent utiliser une URL HTTPS.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("L'URL MCP ne doit contenir ni identifiants, ni paramètres, ni fragment.")
    if port not in (None, 443):
        raise ValueError("Seul le port HTTPS standard 443 est autorisé pour MCP.")
    host = _normalize_dns_name(parsed.hostname)
    if not host:
        raise ValueError("Le nom de domaine du serveur MCP est invalide.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("Les adresses IP littérales ne sont pas autorisées pour MCP.")
    from urllib.parse import unquote
    decoded_path = parsed.path or "/"
    # Decode repeatedly because an upstream HTTP stack may decode more than once.
    for _ in range(4):
        next_path = unquote(decoded_path)
        if next_path == decoded_path:
            break
        decoded_path = next_path
    if (
        not decoded_path.startswith("/")
        or "\\" in decoded_path
        or any(ord(char) < 32 or ord(char) == 127 for char in decoded_path)
        or ".." in decoded_path.split("/")
    ):
        raise ValueError("Chemin du serveur MCP invalide.")
    # Custom domains are allowed only after resolving to a globally routable IP.
    # The outbound request pins this exact IP to prevent DNS rebinding/SSRF.
    if resolve_dns:
        _resolve_public_ip(host)
    return server_url.strip()


def _pin_httpx_request(request: Any, *, hostname: str, pinned_ip: str) -> None:
    """Pin TCP to a previously validated IP while retaining Host and TLS SNI."""
    request_url = request.url
    request_host = str(getattr(request_url, "host", "") or "").lower().rstrip(".")
    request_scheme = str(getattr(request_url, "scheme", "") or "").lower()
    request_port = getattr(request_url, "port", None)
    if request_host != hostname:
        raise OriaMCPError("Le serveur MCP a tenté de contacter un domaine différent.")
    if request_scheme != "https" or request_port not in (None, 443):
        raise OriaMCPError("Le serveur MCP a tenté une connexion hors HTTPS/443.")
    if getattr(request_url, "username", "") or getattr(request_url, "password", ""):
        raise OriaMCPError("Le serveur MCP a tenté d'ajouter des identifiants à l'URL.")
    request.headers["Host"] = hostname
    request.extensions["sni_hostname"] = hostname
    request.url = request_url.copy_with(host=pinned_ip)


def _pinned_request_hooks(hostname: str, pinned_ip: str) -> dict[str, list[Any]]:
    # Restore the logical URL after the network request so the MCP SDK can
    # still recognize and constrain same-origin redirects. TCP already used
    # the pinned IP before this response hook runs.
    original_urls: dict[int, Any] = {}

    async def pin_request(request: Any) -> None:
        original_urls[id(request)] = request.url
        _pin_httpx_request(request, hostname=hostname, pinned_ip=pinned_ip)

    async def restore_logical_url(response: Any) -> None:
        request = getattr(response, "request", None)
        if request is None:
            return
        original = original_urls.pop(id(request), None)
        if original is not None:
            request.url = original

    return {"request": [pin_request], "response": [restore_logical_url]}


def _validated_endpoint(server_url: str) -> tuple[str, str, str]:
    normalized_url = validate_server_url(server_url, resolve_dns=False)
    host = _normalize_dns_name(urlsplit(normalized_url).hostname or "")
    if not host:
        raise ValueError("Le nom de domaine du serveur MCP est invalide.")
    pinned_ip = _resolve_public_ip(host)
    return normalized_url, host, pinned_ip


def catalog() -> list[dict[str, Any]]:
    return [dict(item) for item in CATALOG]


def _connection_aad(user_id: str, connection_id: str) -> str:
    return f"oria-mcp-connection|{user_id}|{connection_id}"


def _connection_row(user_id: str, connection_id: str) -> dict[str, Any] | None:
    response = (
        supabase.table("oria_mcp_connections")
        .select("id,user_id,name,slug,server_url,auth_type,credential_ciphertext,tool_cache,approved_tools,approved_action_tools,direct_action_tools,server_info,status,created_at,updated_at")
        .eq("id", connection_id)
        .eq("user_id", user_id)
        .maybe_single()
        .execute()
    )
    data = getattr(response, "data", None) if response is not None else None
    return data if isinstance(data, dict) else None


def _name_set(values: Any) -> set[str]:
    return {str(name) for name in values if isinstance(name, str)} if isinstance(values, list) else set()


def _filter_approved_tools(
    tool_cache: Any,
    approved_names: Any,
    approved_action_names: Any = None,
    direct_action_names: Any = None,
) -> list[dict[str, Any]]:
    if not isinstance(tool_cache, list):
        return []
    approved_reads = _name_set(approved_names)
    approved_actions = _name_set(approved_action_names)
    direct_actions = _name_set(direct_action_names)
    visible = []
    for item in tool_cache:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        name = item["name"]
        risk = str(item.get("risk") or ("read" if item.get("read_only") is True else "unknown"))
        if risk == "read" and name in approved_reads:
            visible.append({**item, "approved": True, "direct": False})
        elif risk != "read" and name in approved_actions:
            visible.append({**item, "approved": True, "direct": name in direct_actions})
    return visible


def _validated_names(
    tool_cache: Any,
    requested_names: Any,
    *,
    allowed_risks: set[str],
    field_label: str,
) -> list[str]:
    if not isinstance(requested_names, list) or len(requested_names) > MAX_TOOLS_PER_SERVER:
        raise ValueError(f"La liste {field_label} est invalide.")
    candidates = {
        str(item.get("name"))
        for item in (tool_cache if isinstance(tool_cache, list) else [])
        if isinstance(item, dict)
        and item.get("name")
        and str(item.get("risk") or ("read" if item.get("read_only") is True else "unknown")) in allowed_risks
    }
    cleaned: list[str] = []
    for name in requested_names:
        if not isinstance(name, str) or not name.strip() or len(name) > 128:
            raise ValueError(f"Un nom d'outil MCP est invalide dans {field_label}.")
        normalized = name.strip()
        if normalized not in candidates:
            raise ValueError(f"Un outil demandé n'existe pas dans la catégorie {field_label}.")
        cleaned.append(normalized)
    if len(cleaned) != len(set(cleaned)):
        raise ValueError(f"La liste {field_label} contient des doublons.")
    return sorted(cleaned)


def _validated_tool_approvals(tool_cache: Any, requested_names: Any) -> list[str]:
    return _validated_names(
        tool_cache, requested_names, allowed_risks={"read"}, field_label="lecture"
    )


def _validated_action_tool_approvals(tool_cache: Any, requested_names: Any) -> list[str]:
    return _validated_names(
        tool_cache,
        requested_names,
        allowed_risks={"write", "sensitive", "unknown"},
        field_label="actions",
    )


def _validated_direct_action_tools(
    tool_cache: Any, approved_action_names: Any, requested_names: Any
) -> list[str]:
    approved_actions = _name_set(approved_action_names)
    requested = _validated_names(
        tool_cache, requested_names, allowed_risks={"write"}, field_label="actions directes"
    )
    if not set(requested).issubset(approved_actions):
        raise ValueError("Une action directe doit d'abord être autorisée comme outil d'action.")
    return requested


def list_connections(*, user_id: str) -> list[dict[str, Any]]:
    response = (
        supabase.table("oria_mcp_connections")
        .select("id,name,slug,server_url,auth_type,tool_cache,approved_tools,approved_action_tools,direct_action_tools,server_info,status,created_at,updated_at")
        .eq("user_id", user_id)
        .order("created_at")
        .execute()
    )
    rows = response.data or []
    safe: list[dict[str, Any]] = []
    for row in rows[:MAX_CONNECTIONS_PER_USER]:
        if not isinstance(row, dict):
            continue
        cached = row.get("tool_cache") if isinstance(row.get("tool_cache"), list) else []
        approved_names = row.get("approved_tools") if isinstance(row.get("approved_tools"), list) else []
        approved_action_names = row.get("approved_action_tools") if isinstance(row.get("approved_action_tools"), list) else []
        direct_action_names = row.get("direct_action_tools") if isinstance(row.get("direct_action_tools"), list) else []
        approved = _filter_approved_tools(cached, approved_names, approved_action_names, direct_action_names)
        safe.append({
            "id": row.get("id"),
            "name": row.get("name"),
            "slug": row.get("slug"),
            "server_url": row.get("server_url"),
            "auth_type": row.get("auth_type"),
            "status": row.get("status"),
            "tool_count": len(cached),
            "approved_tool_count": len(approved),
            "approved_tools": [item["name"] for item in approved if item.get("risk") == "read"],
            "approved_action_tools": [item["name"] for item in approved if item.get("risk") != "read"],
            "direct_action_tools": [item["name"] for item in approved if item.get("direct") is True],
            # The model executor sees only tools explicitly approved for their risk category.
            "tools": approved,
            "server_info": row.get("server_info") or {},
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        })
    return safe


def get_connection(*, user_id: str, connection_id: str) -> dict[str, Any]:
    row = _connection_row(user_id, connection_id)
    if not row:
        raise ValueError("Connexion MCP introuvable.")
    row.pop("credential_ciphertext", None)
    return row


def approve_tools(
    *,
    user_id: str,
    connection_id: str,
    approved_tools: list[str],
    approved_action_tools: list[str] | None = None,
    direct_action_tools: list[str] | None = None,
) -> dict[str, Any]:
    row = _connection_row(user_id, connection_id)
    if not row:
        raise ValueError("Connexion MCP introuvable.")
    if row.get("status") not in {"connected", "connected_no_read_tools"}:
        raise OriaMCPError("Teste d'abord la connexion MCP avant d'approuver ses outils.")
    selected_reads = _validated_tool_approvals(row.get("tool_cache"), approved_tools)
    selected_actions = _validated_action_tool_approvals(
        row.get("tool_cache"), approved_action_tools or []
    )
    selected_direct = _validated_direct_action_tools(
        row.get("tool_cache"), selected_actions, direct_action_tools or []
    )
    supabase.table("oria_mcp_connections").update({
        "approved_tools": selected_reads,
        "approved_action_tools": selected_actions,
        "direct_action_tools": selected_direct,
        "updated_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }).eq("id", connection_id).eq("user_id", user_id).execute()
    return {
        "success": True,
        "approved_tools": selected_reads,
        "approved_action_tools": selected_actions,
        "direct_action_tools": selected_direct,
        "approved_count": len(selected_reads) + len(selected_actions),
    }


def _auth_token(row: Mapping[str, Any]) -> str | None:
    auth_type = str(row.get("auth_type") or "none")
    if auth_type == "none":
        return None
    if auth_type == "bearer":
        encrypted = str(row.get("credential_ciphertext") or "")
        if not encrypted:
            raise OriaMCPError("Le secret de cette connexion MCP est absent.")
        credentials = legacy_plugins._decrypt_json(
            encrypted,
            aad=_connection_aad(str(row.get("user_id") or ""), str(row.get("id") or "")),
        )
        token = str(credentials.get("bearer_token") or "")
        if not token:
            raise OriaMCPError("Le secret de cette connexion MCP est invalide.")
        return token
    if auth_type in {"github_oauth", "google_oauth"}:
        provider = "github" if auth_type == "github_oauth" else "google"
        connection = legacy_plugins._connection_row(str(row.get("user_id") or ""), provider)
        if not connection or connection.get("status") != "connected":
            raise OriaMCPError(f"Connecte d'abord ton compte {provider.capitalize()} dans Paramètres > Plugins.")
        credentials = legacy_plugins._decode_connection(connection)
        credentials = legacy_plugins._refresh_if_needed(connection, credentials)
        token = str(credentials.get("access_token") or "")
        if not token:
            raise OriaMCPError(f"Le compte {provider.capitalize()} doit être reconnecté.")
        return token
    raise OriaMCPError("Mode d'authentification MCP non pris en charge.")


def _validate_auth_for_host(host: str, auth_type: str) -> None:
    official = OFFICIAL_MCP_HOSTS.get(host)
    if official:
        allowed_auth = set(official["auth"].split(","))
        if auth_type not in allowed_auth:
            raise ValueError("Le mode d'authentification ne correspond pas à ce serveur MCP officiel.")
    elif auth_type not in {"none", "bearer"}:
        raise ValueError("Pour un serveur personnalisé, utilise une clé Bearer ou aucune authentification.")


def create_connection(
    *, user_id: str, name: str, slug: str, server_url: str,
    auth_type: str, bearer_token: str | None = None,
) -> dict[str, Any]:
    if len(name.strip()) < 2 or len(name) > 80:
        raise ValueError("Le nom de la connexion doit contenir entre 2 et 80 caractères.")
    slug = _slug(slug)
    server_url = validate_server_url(server_url)
    host = urlsplit(server_url).hostname.lower().rstrip(".")
    _validate_auth_for_host(host, auth_type)
    if auth_type == "bearer":
        if not isinstance(bearer_token, str) or not 20 <= len(bearer_token.strip()) <= 4096:
            raise ValueError("La clé Bearer doit contenir entre 20 et 4096 caractères.")
    elif bearer_token:
        raise ValueError("Un secret Bearer n'est pas attendu pour cette authentification.")
    elif auth_type in {"google_oauth", "github_oauth"}:
        _auth_token({"auth_type": auth_type, "user_id": user_id})

    existing = list_connections(user_id=user_id)
    if len(existing) >= MAX_CONNECTIONS_PER_USER:
        raise ValueError("Limite de connexions MCP atteinte pour ce compte.")
    if any(item.get("slug") == slug for item in existing):
        raise ValueError("Une connexion MCP utilise déjà cet identifiant.")

    connection_id = str(uuid.uuid4())
    encrypted = None
    if auth_type == "bearer":
        encrypted = legacy_plugins._encrypt_json(
            {"bearer_token": bearer_token.strip()},
            aad=_connection_aad(user_id, connection_id),
        )
    row = {
        "id": connection_id,
        "user_id": user_id,
        "name": name.strip(),
        "slug": slug,
        "server_url": server_url,
        "auth_type": auth_type,
        "credential_ciphertext": encrypted,
        "tool_cache": [],
        "approved_tools": [],
        "approved_action_tools": [],
        "direct_action_tools": [],
        "server_info": {},
        "status": "pending_test",
    }
    supabase.table("oria_mcp_connections").insert(row).execute()
    return get_connection(user_id=user_id, connection_id=connection_id)


def _tool_metadata(tool: Any) -> dict[str, Any] | None:
    original_name = str(_obj_get(tool, "name", "") or "").strip()
    if not original_name or len(original_name) > 128:
        return None
    try:
        schema = _sanitize_schema(_obj_get(tool, "input_schema"))
    except OriaMCPError:
        return None
    annotations = _tool_annotations(tool)
    risk = _tool_risk(tool)
    return {
        "name": original_name,
        "title": str(_obj_get(tool, "title", None) or original_name)[:120],
        "description": str(_obj_get(tool, "description", "") or "")[:1800],
        "input_schema": schema,
        "risk": risk,
        "read_only": risk == "read",
        "destructive_hint": bool(annotations.get("destructiveHint", annotations.get("destructive_hint", False))),
        "idempotent_hint": bool(annotations.get("idempotentHint", annotations.get("idempotent_hint", False))),
    }


async def _discover_async(server_url: str, token: str | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    server_url, hostname, pinned_ip = _validated_endpoint(server_url)
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    timeout = httpx2.Timeout(
        CONNECT_TIMEOUT_SECONDS,
        read=READ_TIMEOUT_SECONDS,
        write=CONNECT_TIMEOUT_SECONDS,
        pool=CONNECT_TIMEOUT_SECONDS,
    )
    async with httpx2.AsyncClient(
        headers=headers,
        timeout=timeout,
        trust_env=False,
        follow_redirects=False,
        event_hooks=_pinned_request_hooks(hostname, pinned_ip),
        limits=httpx2.Limits(max_connections=4, max_keepalive_connections=2),
    ) as http_client:
        async with streamable_http_client(
            server_url,
            http_client=http_client,
            max_sse_event_size=1024 * 1024,
        ) as transport:
            async with Client(transport) as client:
                tools: list[dict[str, Any]] = []
                cursor = None
                for _ in range(MAX_TOOL_PAGES):
                    page = await client.list_tools(cursor=cursor)
                    for tool in _obj_get(page, "tools", []) or []:
                        metadata = _tool_metadata(tool)
                        if metadata:
                            tools.append(metadata)
                        if len(tools) >= MAX_TOOLS_PER_SERVER:
                            break
                    if len(tools) >= MAX_TOOLS_PER_SERVER:
                        break
                    cursor = _obj_get(page, "next_cursor")
                    if not cursor:
                        break
                info = _obj_get(client, "server_info")
                server_info = {
                    "name": str(_obj_get(info, "name", "") or "")[:120],
                    "version": str(_obj_get(info, "version", "") or "")[:80],
                    "protocol_version": str(_obj_get(client, "protocol_version", "") or "")[:80],
                }
                return tools, server_info


async def _call_async(
    server_url: str, token: str | None, tool_name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    server_url, hostname, pinned_ip = _validated_endpoint(server_url)
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    timeout = httpx2.Timeout(
        CONNECT_TIMEOUT_SECONDS,
        read=READ_TIMEOUT_SECONDS,
        write=CONNECT_TIMEOUT_SECONDS,
        pool=CONNECT_TIMEOUT_SECONDS,
    )
    async with httpx2.AsyncClient(
        headers=headers,
        timeout=timeout,
        trust_env=False,
        follow_redirects=False,
        event_hooks=_pinned_request_hooks(hostname, pinned_ip),
        limits=httpx2.Limits(max_connections=4, max_keepalive_connections=2),
    ) as http_client:
        async with streamable_http_client(
            server_url,
            http_client=http_client,
            max_sse_event_size=1024 * 1024,
        ) as transport:
            async with Client(transport) as client:
                result = await client.call_tool(tool_name, arguments)
                if bool(_obj_get(result, "is_error", False)):
                    raise OriaMCPError("Le serveur MCP a refusé l'exécution de cet outil.")
                structured = _obj_get(result, "structured_content")
                if structured is not None:
                    payload: Any = _json_safe(structured)
                else:
                    payload = []
                    for block in list(_obj_get(result, "content", []) or [])[:100]:
                        block_type = str(_obj_get(block, "type", "") or "")
                        if block_type == "text":
                            payload.append(str(_obj_get(block, "text", "") or "")[:MAX_RESULT_CHARS])
                        elif block_type in {"image", "audio", "resource"}:
                            payload.append({"type": block_type, "omitted": True})
                return {"success": True, "tool": tool_name, "result": payload}


def _run_async(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    # The existing chat executor is synchronous. If it is invoked from an
    # event-loop thread, run the MCP lifecycle in a dedicated worker thread.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="oria-mcp") as pool:
        return pool.submit(asyncio.run, coro).result(timeout=READ_TIMEOUT_SECONDS + CONNECT_TIMEOUT_SECONDS + 10)


def test_connection(*, user_id: str, connection_id: str) -> dict[str, Any]:
    row = _connection_row(user_id, connection_id)
    if not row:
        raise ValueError("Connexion MCP introuvable.")
    # Revalidate DNS and pin the selected public IP on every outbound connection
    # to reduce SSRF and DNS-rebinding exposure for both official and custom hosts.
    server_url = validate_server_url(str(row.get("server_url") or ""))
    token = _auth_token(row)
    try:
        tools, server_info = _run_async(_discover_async(server_url, token))
    except OriaMCPError:
        supabase.table("oria_mcp_connections").update({"status": "error"}).eq("id", connection_id).eq("user_id", user_id).execute()
        raise
    except Exception as exc:
        supabase.table("oria_mcp_connections").update({"status": "error"}).eq("id", connection_id).eq("user_id", user_id).execute()
        logger.warning("ORIA_MCP_DISCOVERY_FAILED connection_id=%s error_type=%s", connection_id, type(exc).__name__)
        raise OriaMCPError("Impossible de découvrir les outils de ce serveur MCP. Vérifie son URL et son authentification.") from exc
    supabase.table("oria_mcp_connections").update({
        "tool_cache": tools,
        # Discovery may have changed schemas or risk annotations; require fresh approvals.
        "approved_tools": [],
        "approved_action_tools": [],
        "direct_action_tools": [],
        "server_info": server_info,
        "status": "connected" if tools else "connected_no_read_tools",
        "updated_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
    }).eq("id", connection_id).eq("user_id", user_id).execute()
    return {
        "success": True,
        "server": server_info,
        "read_only_tool_count": sum(1 for item in tools if item.get("risk") == "read"),
        "action_tool_count": sum(1 for item in tools if item.get("risk") != "read"),
        "approved_tool_count": 0,
        "tools": [
            {
                "name": item["name"],
                "title": item["title"],
                "description": item["description"],
                "risk": item["risk"],
                "requires_approval": True,
            }
            for item in tools
        ],
        "note": "Les outils de lecture et d'action sont découverts, mais aucun n'est proposé au modèle avant approbation explicite. Les annotations du serveur restent indicatives.",
    }


def delete_connection(*, user_id: str, connection_id: str) -> None:
    response = (
        supabase.table("oria_mcp_connections")
        .delete()
        .eq("id", connection_id)
        .eq("user_id", user_id)
        .execute()
    )
    if not getattr(response, "data", None):
        # PostgREST may return no representation; verify existence first.
        if _connection_row(user_id, connection_id):
            raise OriaMCPError("La connexion MCP n'a pas pu être supprimée.")


def validate_tool_invocation(
    *,
    user_id: str,
    connection_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    direct_action: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate ownership, approval and schema without calling the remote server."""
    row = _connection_row(user_id, connection_id)
    if not row or row.get("status") not in {"connected", "connected_no_read_tools"}:
        raise OriaMCPError("Cette connexion MCP n'est pas active.")
    cached = row.get("tool_cache") if isinstance(row.get("tool_cache"), list) else []
    definition = next(
        (item for item in cached if isinstance(item, dict) and item.get("name") == tool_name),
        None,
    )
    if not definition:
        raise OriaMCPError("Cet outil MCP n'existe plus sur ce serveur.")

    risk = str(definition.get("risk") or ("read" if definition.get("read_only") is True else "unknown"))
    approved_reads = _name_set(row.get("approved_tools"))
    approved_actions = _name_set(row.get("approved_action_tools"))
    direct_actions = _name_set(row.get("direct_action_tools"))
    if risk == "read":
        if tool_name not in approved_reads:
            raise OriaMCPError("Cet outil de lecture n'a pas été approuvé par l'utilisateur.")
        if direct_action:
            raise OriaMCPError("Un outil de lecture ne nécessite pas le mode d'action directe.")
    else:
        if tool_name not in approved_actions:
            raise OriaMCPError("Cet outil d'action n'a pas été approuvé par l'utilisateur.")
        if direct_action and (risk != "write" or tool_name not in direct_actions):
            raise OriaMCPError("L'exécution directe n'est pas autorisée pour cet outil.")

    if not isinstance(arguments, dict):
        raise ValueError("Arguments MCP invalides.")
    try:
        encoded_arguments = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Arguments MCP non sérialisables.") from exc
    if len(encoded_arguments.encode("utf-8")) > MAX_TOOL_ARGUMENT_BYTES:
        raise ValueError("Arguments MCP trop volumineux.")
    try:
        from jsonschema import validate as validate_json_schema
        validate_json_schema(instance=arguments, schema=definition.get("input_schema") or {"type": "object"})
    except Exception as exc:
        raise ValueError("Les arguments ne respectent pas le schéma de l'outil MCP.") from exc
    return row, definition


def execute_tool_sync(
    *,
    user_id: str,
    connection_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    direct_action: bool = False,
) -> dict[str, Any]:
    row, _definition = validate_tool_invocation(
        user_id=user_id,
        connection_id=connection_id,
        tool_name=tool_name,
        arguments=arguments,
        direct_action=direct_action,
    )
    server_url = validate_server_url(str(row.get("server_url") or ""))
    token = _auth_token(row)
    audit_id = str(uuid.uuid4())
    supabase.table("oria_mcp_tool_action_logs").insert({
        "id": audit_id,
        "user_id": user_id,
        "connection_id": connection_id,
        "tool_name": tool_name[:128],
        "status": "started",
    }).execute()
    try:
        result = _run_async(_call_async(server_url, token, tool_name, arguments))
        serialized = json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str)
        if len(serialized) > MAX_RESULT_CHARS:
            result = {
                "success": True,
                "truncated": True,
                "preview": serialized[:MAX_RESULT_CHARS - 300],
                "note": "Le résultat a été tronqué pour protéger le contexte du modèle.",
            }
        supabase.table("oria_mcp_tool_action_logs").update({
            "status": "success",
            "finished_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
        }).eq("id", audit_id).eq("user_id", user_id).execute()
        return result
    except httpx2.RequestError as exc:
        try:
            supabase.table("oria_mcp_tool_action_logs").update({
                "status": "uncertain",
                "error_code": type(exc).__name__[:80],
                "finished_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            }).eq("id", audit_id).eq("user_id", user_id).execute()
        except Exception:
            logger.exception("ORIA_MCP_AUDIT_FINISH_FAILED audit_id=%s", audit_id)
        raise OriaMCPOutcomeUncertain(
            "Le serveur MCP n'a pas confirmé le résultat. Vérifie le service avant de relancer cette action."
        ) from exc
    except Exception as exc:
        try:
            supabase.table("oria_mcp_tool_action_logs").update({
                "status": "error",
                "error_code": type(exc).__name__[:80],
                "finished_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
            }).eq("id", audit_id).eq("user_id", user_id).execute()
        except Exception:
            logger.exception("ORIA_MCP_AUDIT_FINISH_FAILED audit_id=%s", audit_id)
        if isinstance(exc, (ValueError, OriaMCPError)):
            raise
        logger.warning("ORIA_MCP_TOOL_FAILED audit_id=%s error_type=%s", audit_id, type(exc).__name__)
        raise OriaMCPError("L'outil MCP n'a pas pu être exécuté.") from exc
