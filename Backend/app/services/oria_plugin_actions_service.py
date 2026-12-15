from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, getaddresses
from typing import Any
from urllib.parse import quote as url_quote
from uuid import UUID, uuid4

import httpx

from app.core.supabase import supabase
from app.services import oria_plugins_service as credentials


MAX_ACTION_TTL_SECONDS = 600
MAX_ACTION_PAYLOAD_BYTES = 64_000
MAX_PENDING_ACTIONS = 25

# These names describe the first planned write actions. They are not tool
# registrations: providers remain read-only until scopes and handlers ship.
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
MAX_EMAIL_RECIPIENTS_PER_FIELD = 20
MAX_EMAIL_BODY_CHARS = 20_000
_EMAIL_ADDRESS = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")

ACTION_PROVIDER_ALLOWLIST = {
    "gmail.send_email": "google",
    "github.push_branch_changes": "github",
    "github.create_pull_request": "github",
    "supabase.execute_ddl": "supabase",
    "render.deploy_service": "render",
    "mcp.execute_tool": "mcp",
}


class PluginActionApprovalError(RuntimeError):
    """Base error for the ORIA Plugins approval lifecycle."""


class PluginActionNotAvailable(PluginActionApprovalError):
    """Action is missing, expired, cancelled, or already consumed."""


class PluginActionConfigurationError(PluginActionApprovalError):
    """The approval store or encryption vault is unavailable."""


class PluginActionExecutionError(PluginActionApprovalError):
    """The provider definitively rejected the approved action."""


class PluginActionExecutionUncertain(PluginActionApprovalError):
    """The provider may have accepted the request; it must not be retried blindly."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _action_aad(user_id: str, action_id: str) -> str:
    return f"oria-plugin-pending-action|{user_id}|{action_id}"


def _validate_action_payload(
    *,
    provider: str,
    action_name: str,
    arguments: dict[str, Any],
    preview: dict[str, Any],
    ttl_seconds: int,
) -> dict[str, Any]:
    if ACTION_PROVIDER_ALLOWLIST.get(action_name) != provider:
        raise ValueError("Type d'action ORIA Plugins non autorisé.")
    if not isinstance(arguments, dict) or not isinstance(preview, dict):
        raise ValueError("Les arguments et l'aperçu doivent être des objets.")
    if type(ttl_seconds) is not int or not 30 <= ttl_seconds <= MAX_ACTION_TTL_SECONDS:
        raise ValueError("La durée de confirmation doit être comprise entre 30 et 600 secondes.")
    if not preview:
        raise ValueError("Un aperçu visible doit être fourni avant confirmation.")
    payload = {"arguments": arguments, "preview": preview}
    try:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise ValueError("Le contenu de l'action n'est pas sérialisable.") from exc
    if len(encoded.encode("utf-8")) > MAX_ACTION_PAYLOAD_BYTES:
        raise ValueError("Le contenu de l'action dépasse la limite autorisée.")
    return payload


def _email_recipients(value: Any, field: str, *, required: bool) -> list[str]:
    if value is None or value == "":
        if required:
            raise ValueError(f"Ajoute au moins un destinataire dans le champ {field}.")
        return []
    raw_values = value if isinstance(value, list) else [value]
    if not raw_values or len(raw_values) > MAX_EMAIL_RECIPIENTS_PER_FIELD:
        raise ValueError(f"Le champ {field} accepte au maximum {MAX_EMAIL_RECIPIENTS_PER_FIELD} destinataires.")
    recipients: list[str] = []
    for raw in raw_values:
        if not isinstance(raw, str) or len(raw) > 2_000 or "\r" in raw or "\n" in raw:
            raise ValueError(f"Format de destinataire invalide dans {field}.")
        for display_name, address in getaddresses([raw]):
            address = str(address or "").strip()
            display_name = str(display_name or "").strip()
            if not address:
                continue
            if not _EMAIL_ADDRESS.fullmatch(address) or "\r" in display_name or "\n" in display_name:
                raise ValueError(f"Adresse e-mail invalide dans {field}.")
            recipients.append(formataddr((display_name, address)) if display_name else address)
    if required and not recipients:
        raise ValueError(f"Ajoute au moins un destinataire dans le champ {field}.")
    if len(recipients) > MAX_EMAIL_RECIPIENTS_PER_FIELD:
        raise ValueError(f"Le champ {field} accepte au maximum {MAX_EMAIL_RECIPIENTS_PER_FIELD} destinataires.")
    return recipients


def prepare_gmail_send_action(*, user_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Create an encrypted proposal. This function never calls Gmail."""
    if not isinstance(arguments, dict):
        raise ValueError("Contenu de l'e-mail invalide.")
    to = _email_recipients(arguments.get("to"), "À", required=True)
    cc = _email_recipients(arguments.get("cc"), "Cc", required=False)
    bcc = _email_recipients(arguments.get("bcc"), "Cci", required=False)
    subject = arguments.get("subject")
    body = arguments.get("body")
    if not isinstance(subject, str) or len(subject) > 998 or "\r" in subject or "\n" in subject:
        raise ValueError("L'objet de l'e-mail est invalide ou trop long.")
    if not isinstance(body, str) or not body.strip() or len(body) > MAX_EMAIL_BODY_CHARS:
        raise ValueError("Le contenu de l'e-mail est vide ou dépasse la limite autorisée.")
    if "\x00" in body:
        raise ValueError("Le contenu de l'e-mail contient un caractère interdit.")

    normalized = {
        "to": to,
        "cc": cc,
        "bcc": bcc,
        "subject": subject.strip(),
        "body": body,
    }
    preview = {
        "title": "Envoyer un e-mail via Gmail",
        "to": ", ".join(to),
        "cc": ", ".join(cc),
        "bcc": ", ".join(bcc),
        "subject": subject.strip(),
        "body": body,
    }
    return create_pending_action(
        user_id=user_id,
        provider="google",
        action_name="gmail.send_email",
        arguments=normalized,
        preview=preview,
        ttl_seconds=300,
    )


def _send_action_audit_start(user_id: str) -> str:
    audit_id = str(uuid4())
    try:
        supabase.table("oria_plugin_action_logs").insert({
            "id": audit_id,
            "user_id": str(user_id),
            "provider": "google",
            "tool_name": "gmail_send_email",
            "status": "started",
        }).execute()
    except Exception as exc:
        raise PluginActionConfigurationError(
            "La journalisation ORIA Plugins est indisponible ; envoi annulé."
        ) from exc
    return audit_id


def _send_action_audit_finish(audit_id: str, *, status: str, error_code: str | None = None) -> None:
    try:
        supabase.table("oria_plugin_action_logs").update({
            "status": status,
            "resource_count": 1 if status == "success" else 0,
            "error_code": error_code,
        }).eq("id", audit_id).execute()
    except Exception:
        # The action lifecycle row still records executing/uncertain/failure.
        pass




GITHUB_API = "https://api.github.com"
SUPABASE_API = "https://api.supabase.com/v1"
RENDER_API = "https://api.render.com/v1"
GITHUB_WRITE_SCOPE = "public_repo"
SUPABASE_DATABASE_WRITE_SCOPE = "database:write"
RENDER_DEPLOY_RUN_SCOPE = "deploys:run"


def _connected_action_token(
    *, user_id: str, provider: str, required_scope: str | None = None
) -> tuple[dict[str, Any], str]:
    connection = credentials._connection_row(str(user_id), provider)
    if not connection or connection.get("status") != "connected":
        raise PluginActionExecutionError(
            f"La connexion {provider} doit être rétablie avant cette action."
        )
    scopes = {str(item) for item in (connection.get("scopes") or [])}
    if required_scope and required_scope not in scopes:
        raise PluginActionExecutionError(
            f"La permission {required_scope} n'est pas activée dans Paramètres > Plugins."
        )
    saved = credentials._decode_connection(connection)
    saved = credentials._refresh_if_needed(connection, saved)
    token = str(saved.get("access_token") or "")
    if not token:
        raise PluginActionExecutionError("La connexion doit être renouvelée.")
    return connection, token


def _validate_repo(value: Any) -> tuple[str, str, str]:
    if not isinstance(value, str) or len(value) > 120:
        raise ValueError("Le dépôt GitHub doit être au format propriétaire/nom.")
    parts = value.strip().split("/")
    if len(parts) != 2 or any(
        re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", part) is None for part in parts
    ):
        raise ValueError("Le dépôt GitHub doit être au format propriétaire/nom.")
    return parts[0], parts[1], f"{parts[0]}/{parts[1]}"


def _validate_git_branch(value: Any, *, new_branch: bool = False) -> str:
    if (
        not isinstance(value, str)
        or len(value) > 180
        or not value
        or value.startswith("/")
        or value.endswith("/")
        or "//" in value
        or ".." in value
        or "@{" in value
        or any(char.isspace() or ord(char) < 32 for char in value)
        or re.fullmatch(r"[A-Za-z0-9._/-]+", value) is None
    ):
        raise ValueError("Le nom de branche GitHub est invalide.")
    if new_branch and (
        value.lower() in {"main", "master", "production", "prod"}
        or not value.startswith("oria/")
    ):
        raise ValueError("Les modifications doivent être publiées sur une branche dédiée commençant par oria/ ; main et production sont interdits.")
    return value


def _safe_github_file_path(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 500
        or value.startswith("/")
        or "\\" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or re.fullmatch(r"[A-Za-z0-9_.@+-]+(?:/[A-Za-z0-9_.@+-]+)*", value) is None
    ):
        raise ValueError("Un chemin de fichier GitHub est invalide.")
    parts = [part.lower() for part in value.split("/")]
    if len(parts) >= 2 and parts[0] == ".github" and parts[1] in {"workflows", "actions"}:
        raise ValueError(
            "Les workflows et actions GitHub ne peuvent pas être modifiés via ORIA Plugins."
        )
    blocked = {
        ".env", ".env.local", ".env.production", ".env.development",
        "id_rsa", "id_ed25519", "credentials.json", "service-account.json",
        ".npmrc", ".pypirc", "known_hosts",
    }
    if any(
        part in blocked or part.startswith(".env.")
        or part.endswith((".pem", ".key", ".p12", ".pfx", ".jks"))
        for part in parts
    ):
        raise ValueError("Les fichiers contenant des secrets ou des clés ne peuvent pas être modifiés via ORIA Plugins.")
    return value


def prepare_github_branch_changes_action(
    *, user_id: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise ValueError("Les modifications GitHub sont invalides.")
    _connected_action_token(
        user_id=user_id, provider="github", required_scope=GITHUB_WRITE_SCOPE
    )
    owner, repo, full_name = _validate_repo(arguments.get("repository"))
    base_branch = _validate_git_branch(arguments.get("base_branch"))
    branch = _validate_git_branch(arguments.get("new_branch"), new_branch=True)
    message = arguments.get("commit_message")
    if not isinstance(message, str) or not message.strip() or len(message) > 200:
        raise ValueError("Le message de commit doit contenir entre 1 et 200 caractères.")
    files = arguments.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= 15:
        raise ValueError("Une action GitHub doit contenir entre 1 et 15 fichiers.")
    normalized_files = []
    seen_paths = set()
    total_bytes = 0
    for item in files:
        if not isinstance(item, dict):
            raise ValueError("Chaque fichier doit contenir un chemin et un contenu.")
        path = _safe_github_file_path(item.get("path"))
        content = item.get("content")
        if not isinstance(content, str) or "\x00" in content:
            raise ValueError(f"Le contenu du fichier {path} est invalide.")
        encoded_size = len(content.encode("utf-8"))
        total_bytes += encoded_size
        if encoded_size > 12_000 or total_bytes > 20_000:
            raise ValueError("La modification dépasse la limite de 20 Ko de contenu total.")
        if path in seen_paths:
            raise ValueError("Un même fichier ne peut pas apparaître deux fois dans une modification.")
        seen_paths.add(path)
        normalized_files.append({"path": path, "content": content})
    normalized = {
        "repository": full_name,
        "base_branch": base_branch,
        "new_branch": branch,
        "commit_message": message.strip(),
        "files": normalized_files,
    }
    preview = {
        "title": "Créer une branche et publier un commit GitHub",
        "repository": full_name,
        "base_branch": base_branch,
        "new_branch": branch,
        "commit_message": message.strip(),
        "files": normalized_files,
    }
    return create_pending_action(
        user_id=user_id, provider="github", action_name="github.push_branch_changes",
        arguments=normalized, preview=preview, ttl_seconds=600,
    )


def prepare_github_pull_request_action(
    *, user_id: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise ValueError("La Pull Request GitHub est invalide.")
    _connected_action_token(
        user_id=user_id, provider="github", required_scope=GITHUB_WRITE_SCOPE
    )
    _, _, full_name = _validate_repo(arguments.get("repository"))
    head = _validate_git_branch(arguments.get("head_branch"))
    base = _validate_git_branch(arguments.get("base_branch"))
    if head == base:
        raise ValueError("La branche source et la branche cible doivent être différentes.")
    title = arguments.get("title")
    body = arguments.get("body")
    if not isinstance(title, str) or not title.strip() or len(title) > 250:
        raise ValueError("Le titre de la Pull Request est invalide.")
    if not isinstance(body, str) or len(body) > 12_000:
        raise ValueError("La description de la Pull Request est invalide.")
    normalized = {
        "repository": full_name, "head_branch": head, "base_branch": base,
        "title": title.strip(), "body": body,
    }
    preview = {
        "title": "Créer une Pull Request GitHub",
        "repository": full_name, "head_branch": head, "base_branch": base,
        "pull_request_title": title.strip(), "body": body,
        "note": "Cette action ouvre une Pull Request. Elle ne fusionne jamais les branches.",
    }
    return create_pending_action(
        user_id=user_id, provider="github", action_name="github.create_pull_request",
        arguments=normalized, preview=preview, ttl_seconds=600,
    )


def _validate_safe_ddl(project_ref: Any, query: Any) -> tuple[str, str]:
    if not isinstance(project_ref, str) or re.fullmatch(r"[a-z0-9]{10,30}", project_ref) is None:
        raise ValueError("La référence du projet Supabase est invalide.")
    if not isinstance(query, str) or not query.strip() or len(query) > 8_000:
        raise ValueError("La requête SQL est vide ou dépasse 8 Ko.")
    statement = query.strip()
    if statement.endswith(";"):
        statement = statement[:-1].rstrip()
    if (
        not statement
        or ";" in statement
        or "--" in statement
        or "/*" in statement
        or "*/" in statement
        or "\x00" in statement
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", statement)
    ):
        raise ValueError("Une seule instruction SQL sans commentaire est autorisée.")
    allowed = (
        re.match(
            r"(?is)^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?public\.[a-z_][a-z0-9_]*\s*\(",
            statement,
        )
        or re.match(
            r"(?is)^ALTER\s+TABLE\s+(?:ONLY\s+)?public\.[a-z_][a-z0-9_]*\s+ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?[a-z_][a-z0-9_]*\s+",
            statement,
        )
        or re.match(
            r"(?is)^CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?[a-z_][a-z0-9_]*\s+ON\s+public\.[a-z_][a-z0-9_]*\b",
            statement,
        )
    )
    forbidden = (
        r"(?i)\b(DROP|TRUNCATE|DELETE|INSERT|UPDATE|MERGE|COPY|GRANT|REVOKE|"
        r"VACUUM|ANALYZE|REFRESH|DO|CALL|EXECUTE|SECURITY\s+DEFINER|"
        r"RENAME|CASCADE|DISABLE\s+TRIGGER|ENABLE\s+TRIGGER|SET\s+SCHEMA)\b"
    )
    if not allowed or re.search(forbidden, statement):
        raise ValueError(
            "ORIA accepte uniquement CREATE TABLE, ALTER TABLE ... ADD COLUMN et CREATE INDEX sur le schéma public. Les opérations destructrices ou sur les données sont bloquées."
        )
    return project_ref, statement


def prepare_supabase_ddl_action(
    *, user_id: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise ValueError("La modification Supabase est invalide.")
    connection, _ = _connected_action_token(
        user_id=user_id, provider="supabase",
        required_scope=SUPABASE_DATABASE_WRITE_SCOPE,
    )
    project_ref, statement = _validate_safe_ddl(
        arguments.get("project_ref"), arguments.get("query")
    )
    metadata = connection.get("metadata") if isinstance(connection.get("metadata"), dict) else {}
    project_refs = metadata.get("project_refs")
    if not isinstance(project_refs, list) or project_ref not in project_refs:
        raise PluginActionExecutionError(
            "Ce projet n'est pas inclus dans un périmètre Supabase vérifiable. Réautorise le connecteur avec la sélection de projets activée."
        )
    normalized = {"project_ref": project_ref, "query": statement}
    preview = {
        "title": "Exécuter une modification de structure Supabase",
        "project_ref": project_ref,
        "operation": "DDL non destructif",
        "query": statement,
        "note": "L'exécution est limitée à CREATE TABLE, ADD COLUMN et CREATE INDEX dans public.",
    }
    return create_pending_action(
        user_id=user_id, provider="supabase", action_name="supabase.execute_ddl",
        arguments=normalized, preview=preview, ttl_seconds=600,
    )


def prepare_render_deploy_action(
    *, user_id: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise ValueError("La demande de déploiement Render est invalide.")
    service_id = arguments.get("service_id")
    if not isinstance(service_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{5,128}", service_id) is None:
        raise ValueError("L'identifiant du service Render est invalide.")
    commit_id = arguments.get("commit_id")
    if commit_id is not None and (
        not isinstance(commit_id, str)
        or re.fullmatch(r"[0-9a-fA-F]{7,64}", commit_id) is None
    ):
        raise ValueError("Le SHA de commit Render doit contenir de 7 à 64 caractères hexadécimaux.")
    _connected_action_token(
        user_id=user_id, provider="render",
        required_scope=RENDER_DEPLOY_RUN_SCOPE,
    )
    normalized = {"service_id": service_id, "commit_id": commit_id}
    preview = {
        "title": "Lancer un déploiement Render",
        "service_id": service_id,
        "commit_id": commit_id or "Dernier commit de la branche liée au service",
        "build_cache": "Conservé",
        "note": "Aucune variable d'environnement ni configuration du service ne sera modifiée.",
    }
    return create_pending_action(
        user_id=user_id, provider="render", action_name="render.deploy_service",
        arguments=normalized, preview=preview, ttl_seconds=600,
    )


def _external_audit_start(*, user_id: str, provider: str, tool_name: str) -> str:
    audit_id = str(uuid4())
    try:
        supabase.table("oria_plugin_action_logs").insert({
            "id": audit_id, "user_id": str(user_id), "provider": provider,
            "tool_name": tool_name, "status": "started",
        }).execute()
    except Exception as exc:
        raise PluginActionConfigurationError(
            "La journalisation ORIA Plugins est indisponible ; action annulée."
        ) from exc
    return audit_id


def _external_audit_finish(
    audit_id: str, *, status: str, error_code: str | None = None
) -> None:
    try:
        supabase.table("oria_plugin_action_logs").update({
            "status": status,
            "resource_count": 1 if status == "success" else 0,
            "error_code": error_code,
        }).eq("id", audit_id).execute()
    except Exception:
        pass


def _provider_json_request(
    client: httpx.Client, method: str, url: str, *,
    headers: dict[str, str], json_body: dict[str, Any] | None = None,
    provider: str,
    user_id: str,
) -> Any:
    try:
        response = client.request(
            method, url, headers=headers, json=json_body
        )
    except httpx.RequestError as exc:
        raise PluginActionExecutionUncertain(
            f"{provider} n'a pas confirmé le résultat. Vérifie le service avant de préparer une nouvelle action."
        ) from exc
    if response.status_code == 401:
        credentials.mark_connection_status(
            user_id=str(user_id), provider=provider, status="reauth_required"
        )
        raise PluginActionExecutionError(
            f"La connexion {provider} a expiré. Reconnecte le fournisseur."
        )
    if response.status_code == 429 or response.status_code >= 500:
        raise PluginActionExecutionUncertain(
            f"{provider} n'a pas confirmé le résultat. Vérifie l'historique du fournisseur avant de recommencer."
        )
    if response.status_code >= 400:
        if response.status_code == 403:
            raise PluginActionExecutionError(
                f"{provider} a refusé cette opération : vérifie les permissions accordées au connecteur et l'accès à la ressource."
            )
        raise PluginActionExecutionError(
            f"{provider} a refusé l'opération (HTTP {response.status_code}). Vérifie la ressource et les autorisations."
        )
    if not response.content:
        return {}
    try:
        return response.json()
    except ValueError as exc:
        raise PluginActionExecutionUncertain(
            f"{provider} a répondu sans résultat vérifiable. Vérifie l'état de l'action avant de recommencer."
        ) from exc


def _execute_github_branch_changes(
    *, client: httpx.Client, token: str, arguments: dict[str, Any], user_id: str
) -> dict[str, Any]:
    owner, repo, full_name = _validate_repo(arguments.get("repository"))
    base_branch = _validate_git_branch(arguments.get("base_branch"))
    branch = _validate_git_branch(arguments.get("new_branch"), new_branch=True)
    message = str(arguments.get("commit_message") or "")
    files = arguments.get("files")
    if not isinstance(files, list) or not files:
        raise PluginActionExecutionError("La liste des fichiers GitHub est vide.")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    root = f"{GITHUB_API}/repos/{owner}/{repo}"
    repository = _provider_json_request(
        client, "GET", root, headers=headers, provider="github", user_id=user_id
    )
    if not isinstance(repository, dict) or repository.get("private") is True:
        raise PluginActionExecutionError("ORIA autorise les écritures uniquement sur des dépôts publics.")
    if repository.get("archived") is True:
        raise PluginActionExecutionError("Ce dépôt GitHub est archivé et ne peut pas être modifié.")
    permissions = repository.get("permissions") if isinstance(repository.get("permissions"), dict) else {}
    if permissions.get("push") is not True:
        raise PluginActionExecutionError("Le compte GitHub connecté ne dispose pas du droit push sur ce dépôt.")
    base_ref = _provider_json_request(
        client, "GET", f"{root}/git/ref/heads/{url_quote(base_branch, safe='')}",
        headers=headers, provider="github", user_id=user_id,
    )
    base_object = base_ref.get("object") if isinstance(base_ref, dict) else {}
    base_sha = str((base_object or {}).get("sha") or "")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", base_sha):
        raise PluginActionExecutionError("Impossible de résoudre le commit de base GitHub.")
    base_commit = _provider_json_request(
        client, "GET", f"{root}/git/commits/{base_sha}",
        headers=headers, provider="github", user_id=user_id,
    )
    base_tree = base_commit.get("tree") if isinstance(base_commit, dict) else {}
    base_tree_sha = str((base_tree or {}).get("sha") or "")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", base_tree_sha):
        raise PluginActionExecutionError("Impossible de résoudre l'arborescence de base GitHub.")
    entries = []
    for item in files:
        path = _safe_github_file_path(item.get("path"))
        content = item.get("content")
        if not isinstance(content, str) or "\x00" in content:
            raise PluginActionExecutionError(f"Le contenu du fichier {path} est invalide.")
        blob = _provider_json_request(
            client, "POST", f"{root}/git/blobs", headers=headers,
            json_body={"content": content, "encoding": "utf-8"},
            provider="github", user_id=user_id,
        )
        blob_sha = str(blob.get("sha") or "") if isinstance(blob, dict) else ""
        if not re.fullmatch(r"[0-9a-fA-F]{40}", blob_sha):
            raise PluginActionExecutionUncertain("GitHub n'a pas confirmé la création du contenu de fichier.")
        entries.append({"path": path, "mode": "100644", "type": "blob", "sha": blob_sha})
    tree = _provider_json_request(
        client, "POST", f"{root}/git/trees", headers=headers,
        json_body={"base_tree": base_tree_sha, "tree": entries},
        provider="github", user_id=user_id,
    )
    tree_sha = str(tree.get("sha") or "") if isinstance(tree, dict) else ""
    if not re.fullmatch(r"[0-9a-fA-F]{40}", tree_sha):
        raise PluginActionExecutionUncertain("GitHub n'a pas confirmé la nouvelle arborescence.")
    commit = _provider_json_request(
        client, "POST", f"{root}/git/commits", headers=headers,
        json_body={"message": message, "tree": tree_sha, "parents": [base_sha]},
        provider="github", user_id=user_id,
    )
    commit_sha = str(commit.get("sha") or "") if isinstance(commit, dict) else ""
    if not re.fullmatch(r"[0-9a-fA-F]{40}", commit_sha):
        raise PluginActionExecutionUncertain("GitHub n'a pas confirmé le commit.")
    created_ref = _provider_json_request(
        client, "POST", f"{root}/git/refs", headers=headers,
        json_body={"ref": f"refs/heads/{branch}", "sha": commit_sha},
        provider="github", user_id=user_id,
    )
    object_data = created_ref.get("object") if isinstance(created_ref, dict) else {}
    if not isinstance(object_data, dict) or str(object_data.get("sha") or "") != commit_sha:
        raise PluginActionExecutionUncertain("La branche a peut-être été créée, mais GitHub n'a pas fourni de confirmation vérifiable.")
    return {
        "repository": full_name, "branch": branch, "base_branch": base_branch,
        "commit_sha": commit_sha, "files_count": len(entries),
        "url": f"https://github.com/{owner}/{repo}/tree/{url_quote(branch, safe='')}",
    }


def _execute_github_pull_request(
    *, client: httpx.Client, token: str, arguments: dict[str, Any], user_id: str
) -> dict[str, Any]:
    owner, repo, full_name = _validate_repo(arguments.get("repository"))
    head = _validate_git_branch(arguments.get("head_branch"))
    base = _validate_git_branch(arguments.get("base_branch"))
    if head == base:
        raise PluginActionExecutionError("La branche source et la branche cible doivent être différentes.")
    headers = {
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    response = _provider_json_request(
        client, "POST", f"{GITHUB_API}/repos/{owner}/{repo}/pulls",
        headers=headers,
        json_body={
            "title": str(arguments.get("title") or ""),
            "head": head,
            "base": base,
            "body": str(arguments.get("body") or ""),
        },
        provider="github", user_id=user_id,
    )
    if not isinstance(response, dict) or not response.get("number") or not response.get("html_url"):
        raise PluginActionExecutionUncertain("GitHub a répondu sans confirmer la Pull Request.")
    return {
        "repository": full_name, "pull_request_number": int(response["number"]),
        "url": str(response["html_url"])[:500], "state": str(response.get("state") or "open"),
        "merged": False,
    }


def _execute_supabase_ddl(
    *, client: httpx.Client, token: str, arguments: dict[str, Any], user_id: str
) -> dict[str, Any]:
    project_ref, statement = _validate_safe_ddl(
        arguments.get("project_ref"), arguments.get("query")
    )
    connection = credentials._connection_row(str(user_id), "supabase") or {}
    metadata = connection.get("metadata") if isinstance(connection.get("metadata"), dict) else {}
    project_refs = metadata.get("project_refs")
    if not isinstance(project_refs, list) or project_ref not in project_refs:
        raise PluginActionExecutionError("Ce projet n'est plus inclus dans l'autorisation Supabase.")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    response = _provider_json_request(
        client, "POST", f"{SUPABASE_API}/projects/{project_ref}/database/query",
        headers=headers, json_body={"query": statement, "read_only": False},
        provider="supabase", user_id=user_id,
    )
    return {
        "project_ref": project_ref, "operation": "ddl_executed",
        "result_received": isinstance(response, (dict, list)),
    }


def _execute_render_deploy(
    *, client: httpx.Client, token: str, arguments: dict[str, Any], user_id: str
) -> dict[str, Any]:
    service_id = arguments.get("service_id")
    if not isinstance(service_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{5,128}", service_id) is None:
        raise PluginActionExecutionError("L'identifiant du service Render est invalide.")
    commit_id = arguments.get("commit_id")
    if commit_id is not None and (
        not isinstance(commit_id, str) or re.fullmatch(r"[0-9a-fA-F]{7,64}", commit_id) is None
    ):
        raise PluginActionExecutionError("Le SHA de commit Render est invalide.")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    payload: dict[str, Any] = {"clearCache": "do_not_clear"}
    if commit_id:
        payload["commitId"] = commit_id
    response = _provider_json_request(
        client, "POST", f"{RENDER_API}/services/{service_id}/deploys",
        headers=headers, json_body=payload, provider="render", user_id=user_id,
    )
    deploy_id = str(response.get("id") or "") if isinstance(response, dict) else ""
    if not deploy_id:
        raise PluginActionExecutionUncertain("Render a peut-être démarré le déploiement, mais n'a pas retourné d'identifiant vérifiable.")
    return {
        "service_id": service_id, "deploy_id": deploy_id,
        "status": str(response.get("status") or "created"),
        "commit_id": str((response.get("commit") or {}).get("id") or commit_id or ""),
    }


def _execute_external_claimed_action(
    *, action: dict[str, Any], user_id: str
) -> dict[str, Any]:
    action_name = str(action.get("action_name") or "")
    provider = ACTION_PROVIDER_ALLOWLIST.get(action_name)
    arguments = action.get("_arguments")
    action_id = str(action.get("id") or "")
    if not provider or not isinstance(arguments, dict):
        raise PluginActionNotAvailable("Cette action ORIA Plugins n'est pas autorisée.")
    if action_name == "mcp.execute_tool":
        connection_id = arguments.get("connection_id")
        tool_name = arguments.get("tool_name")
        tool_arguments = arguments.get("arguments")
        if not isinstance(connection_id, str) or not connection_id:
            raise PluginActionNotAvailable("La connexion MCP de cette action est invalide.")
        if not isinstance(tool_name, str) or not tool_name or not isinstance(tool_arguments, dict):
            raise PluginActionNotAvailable("Le contenu de cette action MCP est invalide.")

        finalized = False

        def finish_mcp(*, succeeded: bool, uncertain: bool = False, summary: dict[str, Any] | None = None) -> None:
            nonlocal finalized
            finish_claimed_action(
                action_id=action_id,
                user_id=user_id,
                succeeded=succeeded,
                uncertain=uncertain,
                result_summary=summary or {},
            )
            finalized = True

        from app.services import oria_mcp_service
        try:
            result = oria_mcp_service.execute_tool_sync(
                user_id=user_id,
                connection_id=connection_id,
                tool_name=tool_name,
                arguments=tool_arguments,
            )
            finish_mcp(
                succeeded=True,
                summary={"connection_id": connection_id, "tool_name": tool_name, "success": True},
            )
            return result
        except oria_mcp_service.OriaMCPOutcomeUncertain as exc:
            if not finalized:
                try:
                    finish_mcp(
                        succeeded=False,
                        uncertain=True,
                        summary={"connection_id": connection_id, "tool_name": tool_name, "error_code": "outcome_uncertain"},
                    )
                except Exception:
                    pass
            raise PluginActionExecutionUncertain(str(exc)) from exc
        except Exception as exc:
            if not finalized:
                try:
                    finish_mcp(
                        succeeded=False,
                        summary={"connection_id": connection_id, "tool_name": tool_name, "error_code": type(exc).__name__[:80]},
                    )
                except Exception:
                    pass
            if isinstance(exc, PluginActionApprovalError):
                raise
            raise PluginActionExecutionError(
                "L'outil MCP n'a pas pu être exécuté après confirmation."
            ) from exc

    required_scopes = {
        "github.push_branch_changes": GITHUB_WRITE_SCOPE,
        "github.create_pull_request": GITHUB_WRITE_SCOPE,
        "supabase.execute_ddl": SUPABASE_DATABASE_WRITE_SCOPE,
        "render.deploy_service": RENDER_DEPLOY_RUN_SCOPE,
    }
    tool_name = action_name.replace(".", "_")
    audit_id: str | None = None
    finalized = False

    def finish(*, succeeded: bool, uncertain: bool = False, summary: dict[str, Any] | None = None) -> None:
        nonlocal finalized
        finish_claimed_action(
            action_id=action_id, user_id=user_id, succeeded=succeeded,
            uncertain=uncertain, result_summary=summary or {},
        )
        finalized = True

    try:
        # A claimed action must be closed even if audit persistence fails.
        # The provider call stays strictly after the durable audit start.
        audit_id = _external_audit_start(
            user_id=user_id, provider=provider, tool_name=tool_name
        )
        _, token = _connected_action_token(
            user_id=user_id, provider=provider,
            required_scope=required_scopes.get(action_name),
        )
        with httpx.Client(timeout=25.0, follow_redirects=False) as client:
            if action_name == "github.push_branch_changes":
                summary = _execute_github_branch_changes(
                    client=client, token=token, arguments=arguments, user_id=user_id
                )
            elif action_name == "github.create_pull_request":
                summary = _execute_github_pull_request(
                    client=client, token=token, arguments=arguments, user_id=user_id
                )
            elif action_name == "supabase.execute_ddl":
                summary = _execute_supabase_ddl(
                    client=client, token=token, arguments=arguments, user_id=user_id
                )
            elif action_name == "render.deploy_service":
                summary = _execute_render_deploy(
                    client=client, token=token, arguments=arguments, user_id=user_id
                )
            else:
                raise PluginActionNotAvailable("Cette action ORIA Plugins n'est pas prise en charge.")
        try:
            finish(succeeded=True, summary=summary)
        except Exception as exc:
            if audit_id is not None:
                _external_audit_finish(audit_id, status="error", error_code="local_finalization_failed")
            raise PluginActionExecutionUncertain(
                "Le fournisseur a peut-être exécuté l'action, mais ORIA n'a pas pu enregistrer le résultat. Vérifie l'historique du fournisseur avant de recommencer."
            ) from exc
        if audit_id is not None:
            _external_audit_finish(audit_id, status="success")
        return summary
    except PluginActionExecutionUncertain as exc:
        if not finalized:
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": "provider_outcome_uncertain"})
            except Exception:
                pass
        if audit_id is not None:
            _external_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
        raise
    except Exception as exc:
        if not finalized:
            try:
                finish(succeeded=False, summary={"error_code": type(exc).__name__[:80]})
            except Exception:
                pass
        if audit_id is not None:
            _external_audit_finish(audit_id, status="error", error_code=type(exc).__name__[:80])
        if isinstance(exc, PluginActionApprovalError):
            raise
        raise PluginActionExecutionError(
            "L'action externe n'a pas pu être exécutée."
        ) from exc


def execute_claimed_action(*, action: dict[str, Any], user_id: str) -> dict[str, Any]:
    """Execute one atomically claimed action. Uncertain outcomes are never retried."""
    if action.get("status") != "executing":
        raise PluginActionNotAvailable("Cette action ne peut pas être exécutée.")
    if action.get("action_name") != "gmail.send_email":
        return _execute_external_claimed_action(action=action, user_id=user_id)
    if action.get("action_name") != "gmail.send_email" or action.get("status") != "executing":
        raise PluginActionNotAvailable("Cette action ne peut pas être exécutée.")
    arguments = action.get("_arguments")
    if not isinstance(arguments, dict):
        raise PluginActionConfigurationError("Contenu chiffré de l'action invalide.")

    action_id = str(action.get("id") or "")
    finalized = False
    audit_id: str | None = None

    def finish(*, succeeded: bool, uncertain: bool = False, summary: dict[str, Any] | None = None) -> None:
        nonlocal finalized
        finish_claimed_action(
            action_id=action_id,
            user_id=user_id,
            succeeded=succeeded,
            uncertain=uncertain,
            result_summary=summary or {},
        )
        finalized = True

    try:
        connection = credentials._connection_row(str(user_id), "google")
        if not connection or connection.get("status") != "connected":
            raise PluginActionExecutionError("La connexion Gmail doit être renouvelée.")
        scopes = set(str(item) for item in (connection.get("scopes") or []))
        if GMAIL_SEND_SCOPE not in scopes:
            raise PluginActionExecutionError(
                "L'envoi Gmail n'est pas autorisé. Active cette permission dans Paramètres > Plugins."
            )
        saved_credentials = credentials._decode_connection(connection)
        saved_credentials = credentials._refresh_if_needed(connection, saved_credentials)
        token = str(saved_credentials.get("access_token") or "")
        if not token:
            raise PluginActionExecutionError("La connexion Gmail doit être renouvelée.")

        message = EmailMessage()
        message["To"] = ", ".join(arguments.get("to") or [])
        if arguments.get("cc"):
            message["Cc"] = ", ".join(arguments["cc"])
        if arguments.get("bcc"):
            message["Bcc"] = ", ".join(arguments["bcc"])
        message["Subject"] = str(arguments.get("subject") or "")
        message.set_content(str(arguments.get("body") or ""))
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")

        # Audit must be durable before the external side effect starts.
        audit_id = _send_action_audit_start(str(user_id))
        try:
            with httpx.Client(timeout=20.0, follow_redirects=False) as client:
                response = client.post(
                    GMAIL_SEND_URL,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                    json={"raw": raw},
                )
        except httpx.RequestError as exc:
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": "provider_outcome_uncertain"})
            except Exception:
                # Keep the action un-replayable in executing if the state store is down.
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
            raise PluginActionExecutionUncertain(
                "Gmail n'a pas confirmé le résultat de l'envoi. Vérifie ta boîte d'envoi avant de recommencer."
            ) from exc

        if response.status_code >= 500 or response.status_code == 429:
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": f"provider_http_{response.status_code}"})
            except Exception:
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
            raise PluginActionExecutionUncertain(
                "Gmail n'a pas confirmé le résultat de l'envoi. Vérifie ta boîte d'envoi avant de recommencer."
            )

        if response.status_code == 401:
            credentials.mark_connection_status(
                user_id=str(user_id), provider="google", status="reauth_required"
            )
            raise PluginActionExecutionError("La connexion Gmail a expiré. Reconnecte Gmail.")
        if response.status_code >= 400:
            raise PluginActionExecutionError(
                "Gmail a refusé l'envoi. Vérifie les destinataires et les autorisations, puis prépare un nouvel e-mail."
            )

        try:
            provider_result = response.json()
        except ValueError as exc:
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": "provider_response_unreadable"})
            except Exception:
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
            raise PluginActionExecutionUncertain(
                "Gmail a répondu sans résultat vérifiable. Vérifie ta boîte d'envoi avant de recommencer."
            ) from exc
        if not isinstance(provider_result, dict) or not provider_result.get("id"):
            try:
                finish(succeeded=False, uncertain=True, summary={"error_code": "provider_message_id_missing"})
            except Exception:
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="provider_outcome_uncertain")
            raise PluginActionExecutionUncertain(
                "Gmail n'a pas fourni de confirmation exploitable. Vérifie ta boîte d'envoi avant de recommencer."
            )

        summary = {
            "provider_message_id": str(provider_result["id"])[:200],
            "provider_thread_id": str(provider_result.get("threadId") or "")[:200],
        }
        try:
            finish(succeeded=True, summary=summary)
        except Exception as exc:
            # Gmail already accepted the message. Never turn a failed local
            # finalization into a retryable action or mark it as a clear failure.
            try:
                finish(
                    succeeded=False,
                    uncertain=True,
                    summary={
                        "provider_message_id": str(provider_result["id"])[:200],
                        "error_code": "local_finalization_failed",
                    },
                )
            except Exception:
                pass
            _send_action_audit_finish(audit_id, status="error", error_code="local_finalization_failed")
            raise PluginActionExecutionUncertain(
                "Gmail a accepté l'e-mail, mais ORIA n'a pas pu enregistrer le résultat. Vérifie ta boîte d'envoi ; ne renvoie pas ce message."
            ) from exc
        _send_action_audit_finish(audit_id, status="success")
        return summary

    except PluginActionExecutionUncertain:
        raise
    except Exception as exc:
        if not finalized:
            try:
                finish(
                    succeeded=False,
                    summary={"error_code": type(exc).__name__[:80]},
                )
            except Exception:
                # If finalization fails, the row remains executing and cannot
                # be claimed a second time. Operators must reconcile it manually.
                pass
        if audit_id:
            _send_action_audit_finish(
                audit_id, status="error", error_code=type(exc).__name__[:80]
            )
        if isinstance(exc, PluginActionApprovalError):
            raise
        raise PluginActionExecutionError(
            "L'envoi Gmail n'a pas pu être exécuté."
        ) from exc


def _rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, dict):
        return [data]
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return []
    if isinstance(data, list):
        result = []
        for item in data:
            if isinstance(item, str):
                try:
                    item = json.loads(item)
                except ValueError:
                    continue
            if isinstance(item, dict):
                result.append(item)
        return result
    return []


def _decode_action(row: dict[str, Any], *, user_id: str) -> dict[str, Any]:
    saved_user_id = str(row.get("user_id") or "")
    action_id = str(row.get("id") or "")
    if not action_id or saved_user_id != str(user_id):
        raise PluginActionNotAvailable("Action ORIA Plugins introuvable ou inaccessible.")
    saved_provider = str(row.get("provider") or "")
    saved_action_name = str(row.get("action_name") or "")
    if ACTION_PROVIDER_ALLOWLIST.get(saved_action_name) != saved_provider:
        raise PluginActionNotAvailable("Le fournisseur et le type d'action ne correspondent pas.")
    try:
        payload = credentials._decrypt_json(
            str(row.get("payload_ciphertext") or ""),
            aad=_action_aad(saved_user_id, action_id),
        )
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible de déchiffrer l'action en attente."
        ) from exc
    if not isinstance(payload, dict):
        raise PluginActionConfigurationError("Contenu de confirmation invalide.")
    preview = payload.get("preview")
    arguments = payload.get("arguments")
    if not isinstance(preview, dict) or not isinstance(arguments, dict):
        raise PluginActionConfigurationError("Contenu de confirmation incomplet.")
    return {
        "id": action_id,
        "provider": saved_provider,
        "action_name": saved_action_name,
        "status": str(row.get("status") or ""),
        "created_at": row.get("created_at"),
        "expires_at": row.get("expires_at"),
        "approved_at": row.get("approved_at"),
        "preview": preview,
        # Internal only. Routes must never serialize arguments to the browser.
        "_arguments": arguments,
    }


def create_pending_action(
    *,
    user_id: str,
    provider: str,
    action_name: str,
    arguments: dict[str, Any],
    preview: dict[str, Any],
    ttl_seconds: int = 300,
) -> dict[str, Any]:
    """Persist an encrypted action proposal; it never executes the provider action."""
    uid = str(user_id).strip()
    if not uid:
        raise ValueError("Utilisateur ORIA obligatoire.")
    payload = _validate_action_payload(
        provider=provider,
        action_name=action_name,
        arguments=arguments,
        preview=preview,
        ttl_seconds=ttl_seconds,
    )
    action_id = str(uuid4())
    expires_at = (_now() + timedelta(seconds=ttl_seconds)).isoformat()
    try:
        ciphertext = credentials._encrypt_json(
            payload, aad=_action_aad(uid, action_id)
        )
        (
            supabase.table("oria_plugin_pending_actions")
            .insert({
                "id": action_id,
                "user_id": uid,
                "provider": provider,
                "action_name": action_name,
                "payload_ciphertext": ciphertext,
                "status": "pending",
                "expires_at": expires_at,
            })
            .execute()
        )
    except Exception as exc:
        if isinstance(exc, (ValueError, PluginActionApprovalError)):
            raise
        raise PluginActionConfigurationError(
            "Impossible d'enregistrer la confirmation ORIA Plugins."
        ) from exc
    return {
        "id": action_id,
        "provider": provider,
        "action_name": action_name,
        "status": "pending",
        "created_at": _now().isoformat(),
        "expires_at": expires_at,
        "preview": preview,
    }


def list_pending_actions(*, user_id: str) -> list[dict[str, Any]]:
    uid = str(user_id).strip()
    try:
        response = (
            supabase.table("oria_plugin_pending_actions")
            .select(
                "id,user_id,provider,action_name,payload_ciphertext,status,"
                "created_at,expires_at,approved_at"
            )
            .eq("user_id", uid)
            .in_("status", ["pending", "approved", "executing", "uncertain"])
            .order("created_at", desc=True)
            .limit(MAX_PENDING_ACTIONS)
            .execute()
        )
        rows = _rows(response.data)
        now = _now()
        visible = []
        for row in rows:
            status = str(row.get("status") or "")
            if status in {"pending", "approved"}:
                try:
                    expiry = datetime.fromisoformat(str(row.get("expires_at") or "").replace("Z", "+00:00"))
                except ValueError:
                    continue
                if expiry <= now:
                    continue
            decoded = _decode_action(row, user_id=uid)
            visible.append({key: value for key, value in decoded.items() if key != "_arguments"})
        return visible
    except PluginActionApprovalError:
        raise
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible de récupérer les confirmations ORIA Plugins."
        ) from exc


def _consume_rpc(function_name: str, *, action_id: str, user_id: str) -> dict[str, Any]:
    try:
        UUID(str(action_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Identifiant de confirmation invalide.") from exc
    try:
        response = supabase.rpc(function_name, {
            "p_action_id": str(action_id),
            "p_user_id": str(user_id),
        }).execute()
        rows = _rows(response.data)
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible de valider la confirmation ORIA Plugins."
        ) from exc
    if not rows:
        raise PluginActionNotAvailable(
            "Cette action a expiré, a déjà été utilisée ou n'est plus disponible."
        )
    return rows[0]


def confirm_and_claim_pending_action(*, action_id: str, user_id: str) -> dict[str, Any]:
    """Atomically records consent and claims the action for a single execution."""
    row = _consume_rpc(
        "oria_plugin_confirm_and_claim_action",
        action_id=action_id,
        user_id=str(user_id),
    )
    return _decode_action(row, user_id=str(user_id))


def confirm_pending_action(*, action_id: str, user_id: str) -> dict[str, Any]:
    """Atomic pending -> approved transition, bound to the authenticated owner."""
    row = _consume_rpc(
        "oria_plugin_approve_pending_action",
        action_id=action_id,
        user_id=str(user_id),
    )
    return _decode_action(row, user_id=str(user_id))


def claim_approved_action(*, action_id: str, user_id: str) -> dict[str, Any]:
    """Atomic approved -> executing claim. A second worker cannot claim it again."""
    row = _consume_rpc(
        "oria_plugin_claim_pending_action",
        action_id=action_id,
        user_id=str(user_id),
    )
    return _decode_action(row, user_id=str(user_id))


def finish_claimed_action(
    *,
    action_id: str,
    user_id: str,
    succeeded: bool,
    uncertain: bool = False,
    result_summary: dict[str, Any] | None = None,
) -> None:
    """Close a claimed action without persisting provider response bodies."""
    if type(succeeded) is not bool or type(uncertain) is not bool or (succeeded and uncertain):
        raise ValueError("État final invalide.")
    summary = result_summary or {}
    if not isinstance(summary, dict):
        raise ValueError("Le résumé du résultat doit être un objet.")
    try:
        encoded = json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Résumé du résultat invalide.") from exc
    if len(encoded.encode("utf-8")) > 2_000:
        raise ValueError("Résumé du résultat trop volumineux.")
    try:
        response = (
            supabase.table("oria_plugin_pending_actions")
            .update({
                "status": "uncertain" if uncertain else ("succeeded" if succeeded else "failed"),
                "result_summary": summary,
                "completed_at": _now().isoformat(),
            })
            .eq("id", str(action_id))
            .eq("user_id", str(user_id))
            .eq("status", "executing")
            .select("id")
            .execute()
        )
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible de clôturer l'action ORIA Plugins."
        ) from exc
    if not _rows(response.data):
        raise PluginActionNotAvailable("Action non réclamée ou déjà clôturée.")


def cancel_pending_action(*, action_id: str, user_id: str) -> None:
    try:
        UUID(str(action_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("Identifiant de confirmation invalide.") from exc
    try:
        response = (
            supabase.table("oria_plugin_pending_actions")
            .update({"status": "cancelled", "completed_at": _now().isoformat()})
            .eq("id", str(action_id))
            .eq("user_id", str(user_id))
            .in_("status", ["pending", "approved"])
            .select("id")
            .execute()
        )
    except Exception as exc:
        raise PluginActionConfigurationError(
            "Impossible d'annuler l'action ORIA Plugins."
        ) from exc
    if not _rows(response.data):
        raise PluginActionNotAvailable("Cette action n'est plus annulable.")
