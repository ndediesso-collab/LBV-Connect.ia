from __future__ import annotations

import base64
import json
import logging
import re
import uuid
from typing import Any

from app.core.supabase import supabase
from app.config.credit_costs import OPENROUTER_CHAT_ALLOWED_MODELS_BY_PACK, OPENROUTER_CHAT_MODEL_IDS
from app.services import oria_plugins_service as plugins

logger = logging.getLogger(__name__)

# Les outils ne sont disponibles que lorsque le message demande explicitement
# d'interroger l'un des services connectés. Les outils V1 restent en lecture seule.
_PROVIDER_INTENTS = {
    "google": re.compile(
        r"\b(gmail|google\s*mail|bo[iî]te\s*mail|mes\s*mails?|courriels?|"
        r"emails?|e-mails?|inbox|messages?\s+re[cç]us)\b",
        re.IGNORECASE,
    ),
    "github": re.compile(
        r"\b(github|d[eé]p[oô]ts?|repos?(?:itory)?s?|pull\s*requests?|"
        r"commits?|branches?)\b",
        re.IGNORECASE,
    ),
    "supabase": re.compile(
        r"\b(supabase|projets?\s+supabase|mes\s+projets?\s+backend)\b",
        re.IGNORECASE,
    ),
    "render": re.compile(
        r"\b(render|services?\s+render|instances?\s+render|serveurs?\s+render)\b",
        re.IGNORECASE,
    ),
}


_READ_ACTION_INTENT = re.compile(
    r"\b(consult\w*|recherch\w*|cherch\w*|retrouv\w*|lis\w*|lire|"
    r"ouvr\w*|montre\w*|affich\w*|list\w*|v[eé]rif\w*|regard\w*|"
    r"analys\w*|check|search|read|open|show|list|review|look\s+up)\b",
    re.IGNORECASE,
)


def plugin_tools_requested(message: str) -> bool:
    text = str(message or "")
    # Le connecteur Render V1 ne lit pas les événements de déploiement.
    # Ne pas déclencher la liste des services pour une demande différente.
    if re.search(r"\b(d[eé]ploiements?|deployments?)\b", text, re.IGNORECASE):
        return False
    return bool(_READ_ACTION_INTENT.search(text)) and any(
        pattern.search(text) for pattern in _PROVIDER_INTENTS.values()
    )


def _tool_schema(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
) -> dict[str, Any]:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


_TOOL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "gmail_search_messages": _tool_schema(
        "gmail_search_messages",
        "Recherche des messages Gmail de l'utilisateur connecté. Lecture seule. "
        "À utiliser uniquement si l'utilisateur demande explicitement de consulter ses e-mails.",
        {
            "query": {"type": "string", "description": "Requête de recherche Gmail."},
            "max_results": {
                "type": "integer", "minimum": 1, "maximum": 10,
                "description": "Nombre maximal de messages à retourner, entre 1 et 10.",
            },
        },
        ["query", "max_results"],
    ),
    "gmail_read_message": _tool_schema(
        "gmail_read_message",
        "Lit le contenu texte et les en-têtes d'un message Gmail déjà identifié. "
        "Lecture seule. N'ouvre pas les pièces jointes.",
        {
            "message_id": {"type": "string", "description": "Identifiant Gmail du message."},
        },
        ["message_id"],
    ),
    "github_list_public_repositories": _tool_schema(
        "github_list_public_repositories",
        "Liste au maximum 10 dépôts GitHub publics récemment mis à jour. "
        "N'accède jamais aux dépôts privés.",
        {
            "username": {
                "type": ["string", "null"],
                "description": "Nom d'utilisateur GitHub public à consulter, ou null pour le compte connecté.",
            },
        },
        ["username"],
    ),
    "supabase_list_projects": _tool_schema(
        "supabase_list_projects",
        "Liste les projets Supabase auxquels le compte connecté a accès. "
        "Ne lit aucune table et n'exécute aucune requête SQL.",
        {},
        [],
    ),
    "render_list_services": _tool_schema(
        "render_list_services",
        "Liste les services du compte Render connecté et leur état non sensible. "
        "Ne déclenche aucun déploiement et ne modifie aucune configuration.",
        {},
        [],
    ),
}

_TOOL_PROVIDER = {
    "gmail_search_messages": "google",
    "gmail_read_message": "google",
    "github_list_public_repositories": "github",
    "supabase_list_projects": "supabase",
    "render_list_services": "render",
}

# Tool calling is enabled only for OpenRouter models whose public model pages
# confirm support for the Chat Completions tools/tool_choice parameters.
# Revalidate this list when the ORIA model catalogue changes.
OPENROUTER_PLUGIN_TOOL_MODELS = frozenset({
    "anthropic/claude-haiku-5.5",
    "anthropic/claude-sonnet-5.5",
    "google/gemini-3.5-flash-lite",
})

# Keep reservation and execution limits in one place: the provider loop may
# return at most six tool results, each capped at 24k characters.
MAX_PLUGIN_TOOL_CALLS = 6
MAX_PLUGIN_TOOL_RESULT_CHARS = 24_000
MAX_PLUGIN_TOOL_RESULT_RESERVE_TOKENS = (
    MAX_PLUGIN_TOOL_CALLS * MAX_PLUGIN_TOOL_RESULT_CHARS + 3
) // 4

_SHARED_GROUP_PLUGIN_CONSENT = re.compile(
    r"\bpartage\s+avec\s+le\s+groupe\b",
    re.IGNORECASE,
)
_NEGATED_GROUP_PLUGIN_CONSENT = (
    re.compile(
        r"\bne\s+(?:veux|souhaite|souhaiterais|compte|peux|dois)\s+pas\s+"
        r"partager\s+avec\s+le\s+groupe\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bne\s+(?:\w+\s+){0,2}partage\s+pas\s+avec\s+le\s+groupe\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:pas\s+(?:de\s+)?partage|sans\s+partage|ne\s+pas\s+partager)\s+"
        r"avec\s+le\s+groupe\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bpartage(?:r)?\s+pas\s+avec\s+le\s+groupe\b",
        re.IGNORECASE,
    ),
)


def plugin_group_share_confirmed(message: str) -> bool:
    """True only for an affirmative, non-negated group-sharing instruction."""
    text = str(message or "")
    if not _SHARED_GROUP_PLUGIN_CONSENT.search(text):
        return False
    return not any(pattern.search(text) for pattern in _NEGATED_GROUP_PLUGIN_CONSENT)


class OriaPluginToolExecutor:
    """Exécuteur serveur des outils externes V1, limités à la lecture."""

    MAX_CALLS_PER_TURN = MAX_PLUGIN_TOOL_CALLS

    def __init__(self, user_id: str):
        self.user_id = str(user_id)

    @staticmethod
    def provider_intents(message: str) -> set[str]:
        text = str(message or "")
        return {
            provider
            for provider, pattern in _PROVIDER_INTENTS.items()
            if pattern.search(text)
        }

    def tools_for_message(self, message: str) -> list[dict[str, Any]]:
        requested = self.provider_intents(message)
        if not requested:
            return []
        connections = plugins.list_connections(user_id=self.user_id)
        connected = {
            str(row.get("provider"))
            for row in connections
            if row.get("status") == "connected"
        }
        enabled = requested & connected
        return [
            definition
            for name, definition in _TOOL_DEFINITIONS.items()
            if _TOOL_PROVIDER[name] in enabled
        ]

    def tools_for_openrouter_message(
        self, message: str, *, model: str, pack_id: str, oria_model: str
    ) -> list[dict[str, Any]]:
        """Build tools only for a model in the active ORIA pack and verified for tool calling."""
        allowed = OPENROUTER_CHAT_ALLOWED_MODELS_BY_PACK.get(str(pack_id))
        if allowed is None or oria_model not in allowed:
            raise ValueError("Ce modèle n'appartient pas au pack ORIA actif.")
        if OPENROUTER_CHAT_MODEL_IDS.get(oria_model) != model:
            raise ValueError("Correspondance entre le modèle ORIA et OpenRouter invalide.")
        if model not in OPENROUTER_PLUGIN_TOOL_MODELS:
            raise ValueError(
                "Ce modèle du pack ORIA ne prend pas encore en charge les plugins externes."
            )
        definitions = self.tools_for_message(message)
        tools: list[dict[str, Any]] = []
        for definition in definitions:
            if definition.get("type") != "function":
                continue
            function = {
                key: definition[key]
                for key in ("name", "description", "parameters", "strict")
                if key in definition
            }
            if not function.get("name") or not isinstance(function.get("parameters"), dict):
                raise ValueError("Définition d'outil ORIA invalide.")
            tools.append({"type": "function", "function": function})
        return tools

    def _connection_credentials(self, provider: str) -> dict[str, Any]:
        row = plugins._connection_row(self.user_id, provider)
        if not row or row.get("status") != "connected":
            raise plugins.PluginCredentialError(
                "Ce service n'est pas connecté ou doit être reconnecté dans ORIA Plugins."
            )
        credentials = plugins._decode_connection(row)
        return plugins._refresh_if_needed(row, credentials)

    def _audit_start(self, provider: str, tool_name: str) -> str:
        audit_id = str(uuid.uuid4())
        try:
            supabase.table("oria_plugin_action_logs").insert({
                "id": audit_id,
                "user_id": self.user_id,
                "provider": provider,
                "tool_name": tool_name,
                "status": "started",
            }).execute()
        except Exception as exc:
            # Pas d'action externe si la traçabilité ne peut pas être créée.
            raise RuntimeError(
                "La journalisation ORIA Plugins est indisponible ; action annulée."
            ) from exc
        return audit_id

    def _audit_finish(
        self,
        audit_id: str,
        *,
        status: str,
        resource_count: int = 0,
        error_code: str | None = None,
    ) -> None:
        try:
            supabase.table("oria_plugin_action_logs").update({
                "status": status,
                "resource_count": max(0, min(int(resource_count), 1000)),
                "error_code": (error_code or None),
            }).eq("id", audit_id).eq("user_id", self.user_id).execute()
        except Exception:
            # La tentative reste au statut "started", ce qui signale un
            # rapprochement nécessaire sans masquer le résultat utilisateur.
            logger.exception("ORIA_PLUGIN_AUDIT_UPDATE_FAILED tool_audit_id=%s", audit_id)

    @staticmethod
    def _headers(provider: str, token: str) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {token}"}
        if provider == "github":
            headers.update({
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            })
        return headers

    @staticmethod
    def _decode_gmail_body(payload: Any) -> str:
        pieces: list[str] = []

        def walk(part: Any) -> None:
            if not isinstance(part, dict):
                return
            mime_type = str(part.get("mimeType") or "").lower()
            body = part.get("body") if isinstance(part.get("body"), dict) else {}
            data = body.get("data")
            if mime_type == "text/plain" and isinstance(data, str):
                try:
                    padded = data + ("=" * (-len(data) % 4))
                    decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
                    pieces.append(decoded.decode("utf-8", errors="replace"))
                except Exception:
                    pass
            for child in part.get("parts") or []:
                walk(child)

        walk(payload)
        return "\n".join(pieces).strip()[:8000]

    def _gmail_search(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        query = arguments.get("query")
        max_results = arguments.get("max_results")
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise ValueError("La requête Gmail est invalide.")
        if type(max_results) is not int or not 1 <= max_results <= 10:
            raise ValueError("max_results doit être compris entre 1 et 10.")
        result = plugins._http_json(
            "GET",
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers=self._headers("google", token),
            params={"q": query.strip(), "maxResults": max_results},
        )
        messages = result.get("messages", []) if isinstance(result, dict) else []
        safe_messages = [
            {
                "id": str(item.get("id") or ""),
                "thread_id": str(item.get("threadId") or ""),
            }
            for item in messages[:10]
            if isinstance(item, dict) and item.get("id")
        ]
        return {"success": True, "count": len(safe_messages), "messages": safe_messages}

    def _gmail_read(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        message_id = arguments.get("message_id")
        if not isinstance(message_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,200}", message_id) is None:
            raise ValueError("L'identifiant Gmail est invalide.")
        result = plugins._http_json(
            "GET",
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}",
            headers=self._headers("google", token),
            params={"format": "full"},
        )
        if not isinstance(result, dict):
            raise RuntimeError("Gmail n'a pas retourné de message valide.")
        payload = result.get("payload") if isinstance(result.get("payload"), dict) else {}
        headers = payload.get("headers") if isinstance(payload.get("headers"), list) else []
        wanted = {"subject", "from", "to", "date"}
        safe_headers = {
            str(item.get("name") or "").lower(): str(item.get("value") or "")[:500]
            for item in headers
            if isinstance(item, dict) and str(item.get("name") or "").lower() in wanted
        }
        return {
            "success": True,
            "id": str(result.get("id") or message_id),
            "thread_id": str(result.get("threadId") or ""),
            "snippet": str(result.get("snippet") or "")[:1000],
            "headers": safe_headers,
            "body_text": self._decode_gmail_body(payload),
        }

    def _github_repositories(self, token: str, arguments: dict[str, Any]) -> dict[str, Any]:
        username = arguments.get("username")
        if username is None:
            identity = plugins._http_json(
                "GET", "https://api.github.com/user",
                headers=self._headers("github", token),
            )
            username = identity.get("login") if isinstance(identity, dict) else None
        if not isinstance(username, str) or re.fullmatch(r"[A-Za-z0-9-]{1,39}", username) is None:
            raise ValueError("Le nom d'utilisateur GitHub est invalide.")
        result = plugins._http_json(
            "GET",
            f"https://api.github.com/users/{username}/repos",
            headers=self._headers("github", token),
            params={"sort": "updated", "direction": "desc", "per_page": 10, "type": "public"},
        )
        repositories = result if isinstance(result, list) else []
        safe_repositories = []
        for repo in repositories[:10]:
            if not isinstance(repo, dict) or repo.get("private") is True:
                continue
            safe_repositories.append({
                "name": str(repo.get("full_name") or repo.get("name") or "")[:200],
                "description": str(repo.get("description") or "")[:500],
                "url": str(repo.get("html_url") or "")[:500],
                "language": str(repo.get("language") or "")[:80],
                "stars": int(repo.get("stargazers_count") or 0),
                "updated_at": repo.get("updated_at"),
            })
        return {"success": True, "username": username, "count": len(safe_repositories), "repositories": safe_repositories}

    def _supabase_projects(self, token: str) -> dict[str, Any]:
        result = plugins._http_json(
            "GET", "https://api.supabase.com/v1/projects",
            headers=self._headers("supabase", token),
        )
        projects = result if isinstance(result, list) else []
        safe_projects = []
        for project in projects[:20]:
            if not isinstance(project, dict):
                continue
            safe_projects.append({
                "id": str(project.get("id") or project.get("ref") or "")[:100],
                "name": str(project.get("name") or "")[:200],
                "region": str(project.get("region") or "")[:100],
                "status": str(project.get("status") or project.get("status_label") or "")[:100],
                "created_at": project.get("created_at"),
            })
        return {"success": True, "count": len(safe_projects), "projects": safe_projects}

    def _render_services(self, token: str) -> dict[str, Any]:
        result = plugins._http_json(
            "GET", "https://api.render.com/v1/services",
            headers=self._headers("render", token),
            params={"limit": 20},
        )
        rows = result if isinstance(result, list) else []
        services = []
        for entry in rows[:20]:
            item = entry.get("service") if isinstance(entry, dict) and isinstance(entry.get("service"), dict) else entry
            if not isinstance(item, dict):
                continue
            details = item.get("serviceDetails") if isinstance(item.get("serviceDetails"), dict) else {}
            services.append({
                "id": str(item.get("id") or "")[:100],
                "name": str(item.get("name") or "")[:200],
                "type": str(item.get("type") or "")[:80],
                "region": str(details.get("region") or "")[:80],
                "plan": str(details.get("plan") or "")[:80],
                "suspended": item.get("suspended"),
                "updated_at": item.get("updatedAt"),
            })
        return {"success": True, "count": len(services), "services": services}

    def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        provider = _TOOL_PROVIDER.get(tool_name)
        if provider is None or tool_name not in _TOOL_DEFINITIONS:
            raise ValueError("Outil ORIA Plugins non autorisé.")
        if not isinstance(arguments, dict):
            raise ValueError("Arguments d'outil invalides.")

        audit_id = self._audit_start(provider, tool_name)
        try:
            credentials = self._connection_credentials(provider)
            token = str(credentials.get("access_token") or "")
            if not token:
                raise plugins.PluginCredentialError("La connexion doit être renouvelée.")

            if tool_name == "gmail_search_messages":
                result = self._gmail_search(token, arguments)
            elif tool_name == "gmail_read_message":
                result = self._gmail_read(token, arguments)
            elif tool_name == "github_list_public_repositories":
                result = self._github_repositories(token, arguments)
            elif tool_name == "supabase_list_projects":
                result = self._supabase_projects(token)
            elif tool_name == "render_list_services":
                result = self._render_services(token)
            else:
                raise ValueError("Outil non autorisé.")

            count = int(result.get("count") or 1)
            self._audit_finish(audit_id, status="success", resource_count=count)
            return result
        except plugins.PluginReauthenticationRequired as exc:
            plugins.mark_connection_status(
                user_id=self.user_id, provider=provider, status="reauth_required"
            )
            self._audit_finish(audit_id, status="reauth_required", error_code="reauth_required")
            return {"success": False, "error": "La connexion a expiré ; reconnectez ce service dans ORIA Plugins."}
        except (plugins.PluginCredentialError, ValueError) as exc:
            self._audit_finish(
                audit_id, status="error",
                error_code=type(exc).__name__[:80],
            )
            return {"success": False, "error": str(exc)[:300]}
        except Exception as exc:
            self._audit_finish(
                audit_id, status="error",
                error_code=type(exc).__name__[:80],
            )
            logger.exception("ORIA_PLUGIN_TOOL_FAILED user_id=%s provider=%s tool=%s", self.user_id, provider, tool_name)
            return {"success": False, "error": "Le service externe n'a pas pu répondre à la demande."}
