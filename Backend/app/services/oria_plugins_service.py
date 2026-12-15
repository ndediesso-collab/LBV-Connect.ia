from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException

from app.core.supabase import supabase


PROVIDERS = {"google", "github", "supabase", "render"}
OAUTH_PROVIDERS = {"google", "github", "supabase"}
logger = logging.getLogger(__name__)

STATE_TTL_SECONDS = 600
HTTP_TIMEOUT_SECONDS = 20.0


class PluginConfigurationError(RuntimeError):
    pass


class PluginCredentialError(RuntimeError):
    pass


class PluginReauthenticationRequired(PluginCredentialError):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _encryption_key() -> bytes:
    encoded = os.getenv("ORIA_PLUGINS_ENCRYPTION_KEY", "").strip()
    if not encoded:
        raise PluginConfigurationError(
            "Le coffre ORIA Plugins n'est pas configuré sur le serveur."
        )
    try:
        key = base64.urlsafe_b64decode(encoded.encode("ascii"))
    except Exception as exc:
        raise PluginConfigurationError(
            "La clé de chiffrement ORIA Plugins est invalide."
        ) from exc
    if len(key) != 32:
        raise PluginConfigurationError(
            "La clé de chiffrement ORIA Plugins doit représenter exactement 32 octets."
        )
    return key


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _encrypt_json(payload: dict[str, Any], *, aad: str) -> str:
    nonce = secrets.token_bytes(12)
    plaintext = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    ciphertext = AESGCM(_encryption_key()).encrypt(
        nonce, plaintext, aad.encode("utf-8")
    )
    return "v1." + _b64encode(nonce + ciphertext)


def _decrypt_json(value: str, *, aad: str) -> dict[str, Any]:
    if not value.startswith("v1."):
        raise PluginCredentialError("Version de chiffrement non prise en charge.")
    raw = _b64decode(value[3:])
    if len(raw) < 12 + 16:
        raise PluginCredentialError("Donnée chiffrée incomplète.")
    try:
        plaintext = AESGCM(_encryption_key()).decrypt(
            raw[:12], raw[12:], aad.encode("utf-8")
        )
        decoded = json.loads(plaintext.decode("utf-8"))
    except Exception as exc:
        raise PluginCredentialError(
            "Impossible de déchiffrer les identifiants du connecteur."
        ) from exc
    if not isinstance(decoded, dict):
        raise PluginCredentialError("Format des identifiants invalide.")
    return decoded


def _connection_aad(user_id: str, provider: str, connection_id: str) -> str:
    return f"oria-plugin-connection|{user_id}|{provider}|{connection_id}"


def _state_aad(user_id: str, provider: str, state_hash: str) -> str:
    return f"oria-plugin-oauth-state|{user_id}|{provider}|{state_hash}"


def _provider_config(provider: str) -> dict[str, str]:
    prefix = {
        "google": "ORIA_PLUGIN_GOOGLE",
        "github": "ORIA_PLUGIN_GITHUB",
        "supabase": "ORIA_PLUGIN_SUPABASE",
    }.get(provider)
    if prefix is None:
        raise ValueError("Ce fournisseur ne prend pas en charge OAuth.")

    config = {
        "client_id": os.getenv(f"{prefix}_CLIENT_ID", "").strip(),
        "client_secret": os.getenv(f"{prefix}_CLIENT_SECRET", "").strip(),
        "redirect_uri": os.getenv(f"{prefix}_REDIRECT_URI", "").strip(),
    }
    missing = [key for key, value in config.items() if not value]
    if missing:
        raise PluginConfigurationError(
            f"La configuration OAuth du fournisseur {provider} est incomplète."
        )
    return config


def _oauth_state_insert(
    *, user_id: str, provider: str, state: str, verifier: str | None,
    purpose: str | None = None,
) -> None:
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    payload = {
        "code_verifier": verifier,
        "issued_at": _utcnow().isoformat(),
        "purpose": purpose,
    }
    encrypted = _encrypt_json(
        payload,
        aad=_state_aad(user_id, provider, state_hash),
    )
    expires_at = (_utcnow() + timedelta(seconds=STATE_TTL_SECONDS)).isoformat()
    try:
        (
            supabase.table("oria_plugin_oauth_states")
            .delete()
            .lt("expires_at", _utcnow().isoformat())
            .execute()
        )
        (
            supabase.table("oria_plugin_oauth_states")
            .insert(
                {
                    "state_hash": state_hash,
                    "user_id": user_id,
                    "provider": provider,
                    "payload_ciphertext": encrypted,
                    "expires_at": expires_at,
                }
            )
            .execute()
        )
    except Exception as exc:
        raise PluginConfigurationError(
            "Impossible de préparer la connexion OAuth."
        ) from exc


def _consume_oauth_state(*, state: str, provider: str) -> tuple[str, dict[str, Any]]:
    if not state or len(state) > 256:
        raise PluginCredentialError("État OAuth invalide ou expiré.")
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    try:
        response = supabase.rpc(
            "oria_plugin_consume_oauth_state", {"p_state_hash": state_hash}
        ).execute()
        rows = response.data or []
    except Exception as exc:
        raise PluginConfigurationError(
            "Impossible de valider la tentative OAuth."
        ) from exc

    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows:
        raise PluginCredentialError("État OAuth invalide, expiré ou déjà utilisé.")

    row = rows[0]
    if isinstance(row, str):
        try:
            row = json.loads(row)
        except Exception as exc:
            raise PluginCredentialError("État OAuth illisible.") from exc
    if not isinstance(row, dict):
        raise PluginCredentialError("État OAuth illisible.")

    user_id = str(row.get("user_id") or "")
    saved_provider = str(row.get("provider") or "")
    if not user_id or saved_provider != provider:
        raise PluginCredentialError("Le fournisseur OAuth ne correspond pas.")

    payload = _decrypt_json(
        str(row.get("payload_ciphertext") or ""),
        aad=_state_aad(user_id, provider, state_hash),
    )
    return user_id, payload


def create_oauth_authorization_url(
    *, user_id: str, provider: str, purpose: str | None = None
) -> str:
    if provider not in OAUTH_PROVIDERS:
        raise ValueError("Fournisseur OAuth non pris en charge.")
    allowed_purposes = {
        None,
        "gmail_send_scope_upgrade",
        "github_public_repo_write_upgrade",
        "supabase_database_write_upgrade",
    }
    if purpose not in allowed_purposes:
        raise ValueError("Finalité d'autorisation ORIA Plugins non prise en charge.")
    expected_provider = {
        "gmail_send_scope_upgrade": "google",
        "github_public_repo_write_upgrade": "github",
        "supabase_database_write_upgrade": "supabase",
    }.get(purpose)
    if expected_provider and provider != expected_provider:
        raise ValueError("Cette autorisation complémentaire ne correspond pas au fournisseur.")
    if purpose:
        connection = _connection_row(str(user_id), provider)
        if not connection or connection.get("status") != "connected":
            provider_label = {"google": "Gmail", "github": "GitHub", "supabase": "Supabase"}.get(provider, provider)
            raise PluginCredentialError(
                f"Connecte d'abord {provider_label} avant d'étendre ses permissions."
            )

    config = _provider_config(provider)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64) if provider in {"google", "supabase"} else None
    _oauth_state_insert(
        user_id=user_id, provider=provider, state=state, verifier=verifier,
        purpose=purpose,
    )

    if provider == "google":
        requested_scopes = [
            "openid",
            "email",
            "profile",
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/drive.readonly",
            "https://www.googleapis.com/auth/documents.readonly",
            "https://www.googleapis.com/auth/spreadsheets.readonly",
            "https://www.googleapis.com/auth/presentations.readonly",
            "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
            "https://www.googleapis.com/auth/calendar.events.freebusy",
            "https://www.googleapis.com/auth/calendar.events.readonly",
            "https://www.googleapis.com/auth/userinfo.profile",
            "https://www.googleapis.com/auth/chat.spaces.readonly",
            "https://www.googleapis.com/auth/chat.memberships.readonly",
            "https://www.googleapis.com/auth/chat.messages.readonly",
            "https://www.googleapis.com/auth/tasks.readonly",
            "https://www.googleapis.com/auth/contacts.readonly",
        ]
        if purpose == "gmail_send_scope_upgrade":
            requested_scopes.append("https://www.googleapis.com/auth/gmail.send")
        params: dict[str, str] = {
            "client_id": config["client_id"],
            "redirect_uri": config["redirect_uri"],
            "response_type": "code",
            "scope": " ".join(requested_scopes),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        if verifier:
            params["code_challenge"] = _b64encode(
                hashlib.sha256(verifier.encode("ascii")).digest()
            )
            params["code_challenge_method"] = "S256"
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)

    if provider == "github":
        requested_scopes = ["read:user", "user:email"]
        if purpose == "github_public_repo_write_upgrade":
            # Separate opt-in: public_repo grants write access to public repos only.
            # Private repositories still require a narrowly installed GitHub App.
            requested_scopes.append("public_repo")
        params = {
            "client_id": config["client_id"],
            "redirect_uri": config["redirect_uri"],
            "scope": " ".join(requested_scopes),
            "state": state,
        }
        return "https://github.com/login/oauth/authorize?" + urlencode(params)

    params = {
        "client_id": config["client_id"],
        "redirect_uri": config["redirect_uri"],
        "response_type": "code",
        "state": state,
    }
    if verifier:
        params["code_challenge"] = _b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        )
        params["code_challenge_method"] = "S256"
    return "https://api.supabase.com/v1/oauth/authorize?" + urlencode(params)


def _http_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    json: dict[str, Any] | None = None,
) -> Any:
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False) as client:
            response = client.request(
                method, url, headers=headers, data=data, params=params, json=json
            )
            response.raise_for_status()
            if not response.content:
                return {}
            return response.json()
    except httpx.HTTPStatusError as exc:
        # Do not forward provider response bodies: they can contain sensitive values.
        status = exc.response.status_code
        if status == 401:
            raise PluginReauthenticationRequired(
                "La connexion doit être renouvelée auprès du fournisseur."
            ) from exc
        if status == 403:
            raise PluginCredentialError(
                "Le compte connecté ne dispose pas des autorisations nécessaires."
            ) from exc
        raise PluginCredentialError(
            "Le fournisseur n'a pas pu traiter la demande."
        ) from exc
    except (httpx.TimeoutException, httpx.RequestError, ValueError) as exc:
        raise PluginCredentialError(
            "Le fournisseur est momentanément inaccessible."
        ) from exc


def _post_oauth_token(
    provider: str,
    *,
    grant_type: str,
    code: str | None = None,
    verifier: str | None = None,
    refresh_token: str | None = None,
) -> dict[str, Any]:
    config = _provider_config(provider)
    if provider == "google":
        url = "https://oauth2.googleapis.com/token"
        headers = {"Accept": "application/json"}
        data: dict[str, Any] = {
            "client_id": config["client_id"],
            "client_secret": config["client_secret"],
            "grant_type": grant_type,
        }
        if grant_type == "authorization_code":
            data.update(
                {
                    "code": code or "",
                    "redirect_uri": config["redirect_uri"],
                    "code_verifier": verifier or "",
                }
            )
        else:
            data["refresh_token"] = refresh_token or ""
    elif provider == "github":
        url = "https://github.com/login/oauth/access_token"
        headers = {
            "Accept": "application/json",
        }
        data = {
            "client_id": config["client_id"],
            "client_secret": config["client_secret"],
            "grant_type": grant_type,
        }
        if grant_type == "authorization_code":
            data["code"] = code or ""
            data["redirect_uri"] = config["redirect_uri"]
        else:
            data["refresh_token"] = refresh_token or ""
    else:
        url = "https://api.supabase.com/v1/oauth/token"
        basic = base64.b64encode(
            f'{config["client_id"]}:{config["client_secret"]}'.encode("utf-8")
        ).decode("ascii")
        headers = {
            "Accept": "application/json",
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {"grant_type": grant_type}
        if grant_type == "authorization_code":
            data.update(
                {
                    "code": code or "",
                    "redirect_uri": config["redirect_uri"],
                    "code_verifier": verifier or "",
                }
            )
        else:
            data["refresh_token"] = refresh_token or ""

    result = _http_json("POST", url, headers=headers, data=data)
    if not isinstance(result, dict) or not result.get("access_token"):
        raise PluginCredentialError("Le fournisseur n'a pas retourné de jeton valide.")
    return result


def _expiry_from_token(token: dict[str, Any]) -> str | None:
    try:
        seconds = int(token.get("expires_in"))
    except (TypeError, ValueError):
        return None
    if seconds <= 0:
        return None
    return (_utcnow() + timedelta(seconds=seconds)).isoformat()


def _provider_identity(
    provider: str, access_token: str
) -> tuple[str, str, list[str], dict[str, Any]]:
    headers = {"Authorization": f"Bearer {access_token}"}
    if provider == "google":
        identity = _http_json(
            "GET",
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if not isinstance(identity, dict) or not identity.get("sub"):
            raise PluginCredentialError("Impossible de vérifier le compte Google.")
        label = str(identity.get("email") or "Compte Google")
        return str(identity["sub"]), label, [
            "openid", "email", "profile",
            "https://www.googleapis.com/auth/gmail.readonly",
        ], {"email": identity.get("email"), "verified_email": identity.get("email_verified") is True}

    if provider == "github":
        identity = _http_json(
            "GET", "https://api.github.com/user",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        if not isinstance(identity, dict) or identity.get("id") is None:
            raise PluginCredentialError("Impossible de vérifier le compte GitHub.")
        login = str(identity.get("login") or "Compte GitHub")
        return str(identity["id"]), login, ["read:user", "user:email"], {
            "login": login,
            "avatar_url": identity.get("avatar_url"),
            "html_url": identity.get("html_url"),
        }

    if provider == "supabase":
        projects = _http_json(
            "GET", "https://api.supabase.com/v1/projects",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        project_list = projects if isinstance(projects, list) else []
        return "supabase-platform", "Compte Supabase", [], {
            "project_count": len(project_list),
            "project_refs": [str(item.get("id") or item.get("ref")) for item in project_list if isinstance(item, dict) and re.fullmatch(r"[a-z0-9]{10,30}", str(item.get("id") or item.get("ref") or ""))]
        }

    raise ValueError("Fournisseur non pris en charge.")


def _connection_row(user_id: str, provider: str) -> dict[str, Any] | None:
    try:
        response = (
            supabase.table("oria_plugin_connections")
            .select(
                "id,user_id,provider,provider_account_id,account_label,"
                "credential_ciphertext,scopes,metadata,status,created_at,updated_at"
            )
            .eq("user_id", user_id)
            .eq("provider", provider)
            .maybe_single()
            .execute()
        )
        # On an empty maybe_single() result some PostgREST client versions
        # return None instead of an APIResponse(data=None). That is the normal
        # case for a user's first connection, not a vault failure.
        response_data = getattr(response, "data", None) if response is not None else None
        return response_data if isinstance(response_data, dict) else None
    except Exception as exc:
        raise PluginConfigurationError(
            "Impossible de lire le coffre ORIA Plugins."
        ) from exc


def _save_connection(
    *,
    user_id: str,
    provider: str,
    provider_account_id: str,
    account_label: str,
    credentials: dict[str, Any],
    scopes: list[str],
    metadata: dict[str, Any],
) -> None:
    existing = _connection_row(user_id, provider)
    connection_id = str((existing or {}).get("id") or uuid.uuid4())
    encrypted = _encrypt_json(
        credentials,
        aad=_connection_aad(user_id, provider, connection_id),
    )
    now = _utcnow().isoformat()
    row = {
        "id": connection_id,
        "user_id": user_id,
        "provider": provider,
        "provider_account_id": provider_account_id,
        "account_label": account_label[:200],
        "credential_ciphertext": encrypted,
        "scopes": scopes,
        "metadata": metadata,
        "status": "connected",
        "last_checked_at": now,
        "updated_at": now,
    }
    try:
        supabase.table("oria_plugin_connections").upsert(
            row, on_conflict="user_id,provider"
        ).execute()
    except Exception as exc:
        raise PluginConfigurationError(
            "Impossible d'enregistrer la connexion du fournisseur."
        ) from exc


def complete_oauth_callback(
    *, provider: str, code: str, state: str
) -> str:
    if provider not in OAUTH_PROVIDERS:
        raise ValueError("Fournisseur OAuth non pris en charge.")

    # Stage names are deliberately coarse. Logs must never contain OAuth code,
    # state, verifier, access/refresh token, account label or client secret.
    stage = "consume_state"
    try:
        user_id, state_payload = _consume_oauth_state(state=state, provider=provider)

        purpose = state_payload.get("purpose")
        purpose_provider = {
            "gmail_send_scope_upgrade": "google",
            "github_public_repo_write_upgrade": "github",
            "supabase_database_write_upgrade": "supabase",
        }
        if purpose not in {None, *purpose_provider.keys()}:
            raise PluginCredentialError("Finalité d'autorisation invalide.")
        if purpose and purpose_provider[purpose] != provider:
            raise PluginCredentialError("Finalité d'autorisation incohérente.")

        stage = "validate_pkce"
        verifier = state_payload.get("code_verifier")
        if provider in {"google", "supabase"} and not verifier:
            raise PluginCredentialError("Vérification PKCE absente.")

        stage = "read_existing_connection"
        previous = _connection_row(user_id, provider)
        if purpose and (not previous or previous.get("status") != "connected"):
            raise PluginCredentialError("La connexion doit être rétablie avant l'extension des permissions.")

        previous_credentials: dict[str, Any] = {}
        if previous:
            previous_credentials = _decrypt_json(
                str(previous["credential_ciphertext"]),
                aad=_connection_aad(user_id, provider, str(previous["id"])),
            )

        stage = "exchange_token"
        token = _post_oauth_token(
            provider,
            grant_type="authorization_code",
            code=code,
            verifier=str(verifier) if verifier else None,
        )

        stage = "verify_provider_identity"
        account_id, account_label, scopes, metadata = _provider_identity(
            provider, str(token["access_token"])
        )
        if provider == "google":
            granted_scopes = {item for item in re.split(r"[,\s]+", str(token.get("scope") or "")) if item}
            if not granted_scopes:
                granted_scopes = set(scopes) | set((previous or {}).get("scopes") or [])
            if purpose == "gmail_send_scope_upgrade":
                if "https://www.googleapis.com/auth/gmail.send" not in granted_scopes:
                    raise PluginCredentialError("L'autorisation Gmail d'envoi n'a pas été accordée.")
            # Preserve previously granted Google scopes only if the token response
            # does not expose a scope field; otherwise trust the provider response.
            if not token.get("scope"):
                granted_scopes |= set((previous or {}).get("scopes") or [])
            scopes = sorted(granted_scopes)

        elif provider == "github":
            granted_scopes = {item for item in re.split(r"[,\s]+", str(token.get("scope") or "")) if item}
            if purpose == "github_public_repo_write_upgrade" and "public_repo" not in granted_scopes:
                raise PluginCredentialError("GitHub n'a pas accordé la permission public_repo.")
            scopes = sorted(granted_scopes or set(scopes))

        elif provider == "supabase":
            # Supabase OAuth token exchange does not expose a scope field.
            # This record comes from the user-initiated permission upgrade; the
            # Management API enforces Database: Write when the SQL action runs.
            granted_scopes = set((previous or {}).get("scopes") or [])
            if token.get("scope"):
                granted_scopes.update(str(token.get("scope") or "").split())
            if purpose == "supabase_database_write_upgrade":
                granted_scopes.add("database:write")
            scopes = sorted(granted_scopes)
            project_refs = token.get("project_refs")
            if project_refs is None and isinstance(metadata.get("project_refs"), list):
                project_refs = metadata["project_refs"]
            if project_refs is not None:
                if not isinstance(project_refs, list) or any(
                    not isinstance(item, str) or re.fullmatch(r"[a-z0-9]{10,30}", item) is None
                    for item in project_refs
                ):
                    raise PluginCredentialError("La liste des projets Supabase autorisés est invalide.")
                metadata = {
                    **metadata,
                    "project_refs": sorted(set(project_refs)),
                    "project_access": "selected",
                }
        
        stage = "persist_encrypted_connection"
        credentials = {
            "access_token": str(token["access_token"]),
            "refresh_token": token.get("refresh_token") or previous_credentials.get("refresh_token"),
            "token_type": str(token.get("token_type") or "Bearer"),
            "expires_at": _expiry_from_token(token),
        }
        _save_connection(
            user_id=user_id,
            provider=provider,
            provider_account_id=account_id,
            account_label=account_label,
            credentials=credentials,
            scopes=scopes,
            metadata=metadata,
        )

        logger.info(
            "ORIA Plugins OAuth completed provider=%s stage=connection_persisted",
            provider,
        )
        return user_id
    except Exception:
        logger.exception(
            "ORIA Plugins OAuth failed provider=%s stage=%s",
            provider,
            stage,
        )
        raise


def _decode_connection(row: dict[str, Any]) -> dict[str, Any]:
    return _decrypt_json(
        str(row.get("credential_ciphertext") or ""),
        aad=_connection_aad(
            str(row["user_id"]), str(row["provider"]), str(row["id"])
        ),
    )


def _refresh_if_needed(
    row: dict[str, Any], credentials: dict[str, Any]
) -> dict[str, Any]:
    provider = str(row["provider"])
    expiry = credentials.get("expires_at")
    if not expiry:
        return credentials
    try:
        expires_at = datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
    except ValueError:
        expires_at = _utcnow() - timedelta(seconds=1)
    if expires_at > _utcnow() + timedelta(minutes=2):
        return credentials

    refresh_token = credentials.get("refresh_token")
    if not refresh_token:
        raise PluginReauthenticationRequired("La connexion doit être renouvelée.")
    if provider not in {"google", "supabase"}:
        raise PluginReauthenticationRequired("La connexion doit être renouvelée.")

    token = _post_oauth_token(
        provider,
        grant_type="refresh_token",
        refresh_token=str(refresh_token),
    )
    refreshed = {
        "access_token": str(token["access_token"]),
        "refresh_token": token.get("refresh_token") or refresh_token,
        "token_type": str(token.get("token_type") or "Bearer"),
        "expires_at": _expiry_from_token(token),
    }
    _save_connection(
        user_id=str(row["user_id"]),
        provider=provider,
        provider_account_id=str(row["provider_account_id"]),
        account_label=str(row["account_label"]),
        credentials=refreshed,
        scopes=list(row.get("scopes") or []),
        metadata=dict(row.get("metadata") or {}),
    )
    return refreshed


def list_connections(*, user_id: str) -> list[dict[str, Any]]:
    try:
        response = (
            supabase.table("oria_plugin_connections")
            .select(
                "provider,provider_account_id,account_label,scopes,metadata,"
                "status,last_checked_at,created_at,updated_at"
            )
            .eq("user_id", user_id)
            .order("provider")
            .execute()
        )
        rows = response.data or []
    except Exception as exc:
        # Preserve the generic client-facing message while logging the real
        # PostgREST/Supabase failure for production diagnosis. Never log tokens.
        logger.exception("ORIA Plugins vault read failed")
        raise PluginConfigurationError(
            "Impossible de charger les connexions ORIA Plugins."
        ) from exc

    safe_rows = []
    for row in rows:
        metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        safe_rows.append(
            {
                "provider": row.get("provider"),
                "account_label": row.get("account_label"),
                "status": row.get("status"),
                "scopes": row.get("scopes") or [],
                "last_checked_at": row.get("last_checked_at"),
                "created_at": row.get("created_at"),
                "metadata": {
                    key: metadata[key]
                    for key in ("email", "login", "project_count", "project_refs", "project_access")
                    if key in metadata
                },
            }
        )
    return safe_rows


def _probe_provider(provider: str, credentials: dict[str, Any]) -> dict[str, Any]:
    token = str(credentials.get("access_token") or "")
    if not token:
        raise PluginCredentialError("Identifiants du fournisseur manquants.")
    if provider == "render":
        result = _http_json(
            "GET",
            "https://api.render.com/v1/services",
            headers={"Authorization": f"Bearer {token}"},
            params={"limit": "1"},
        )
        count = len(result) if isinstance(result, list) else 0
        return {"account_label": "Clé API Render", "metadata": {"service_sample_count": count}}

    account_id, account_label, scopes, metadata = _provider_identity(provider, token)
    if provider == "google":
        gmail_profile = _http_json(
            "GET",
            "https://gmail.googleapis.com/gmail/v1/users/me/profile",
            headers={"Authorization": f"Bearer {token}"},
        )
        if not isinstance(gmail_profile, dict):
            raise PluginCredentialError("Impossible de vérifier l'accès Gmail.")
        metadata = {
            **metadata,
            "gmail_messages_total": gmail_profile.get("messagesTotal"),
            "gmail_threads_total": gmail_profile.get("threadsTotal"),
        }
    return {
        "provider_account_id": account_id,
        "account_label": account_label,
        "scopes": scopes,
        "metadata": metadata,
    }


def connect_render(*, user_id: str, api_key: str, allow_deploys: bool = False) -> None:
    key = api_key.strip()
    if len(key) < 20 or len(key) > 4096:
        raise PluginCredentialError("La clé API Render semble invalide.")
    probe = _probe_provider("render", {"access_token": key})
    _save_connection(
        user_id=user_id,
        provider="render",
        provider_account_id="render-api-key",
        account_label=str(probe["account_label"]),
        credentials={"access_token": key, "expires_at": None},
        scopes=["workspace:read", *(["deploys:run"] if allow_deploys else [])],
        metadata={**probe["metadata"], "deploys_enabled": bool(allow_deploys)},
    )


def test_connection(*, user_id: str, provider: str) -> dict[str, Any]:
    if provider not in PROVIDERS:
        raise ValueError("Fournisseur non pris en charge.")
    row = _connection_row(user_id, provider)
    if not row:
        raise PluginCredentialError("Ce fournisseur n'est pas connecté.")

    credentials = _decode_connection(row)
    credentials = _refresh_if_needed(row, credentials)
    probe = _probe_provider(provider, credentials)

    if provider != "render":
        verified_scopes = set(probe.get("scopes") or [])
        if provider in {"google", "github", "supabase"}:
            # Identity probes do not report every previously granted scope. Preserve
            # the explicit grant record; each write endpoint enforces it again at use.
            verified_scopes |= set(row.get("scopes") or [])
        _save_connection(
            user_id=user_id,
            provider=provider,
            provider_account_id=str(probe["provider_account_id"]),
            account_label=str(probe["account_label"]),
            credentials=credentials,
            scopes=sorted(verified_scopes),
            metadata=dict(probe.get("metadata") or {}),
        )
    else:
        try:
            supabase.table("oria_plugin_connections").update(
                {
                    "status": "connected",
                    "last_checked_at": _utcnow().isoformat(),
                    "updated_at": _utcnow().isoformat(),
                }
            ).eq("user_id", user_id).eq("provider", provider).execute()
        except Exception as exc:
            raise PluginConfigurationError("Impossible de mettre à jour le statut.") from exc

    return {
        "provider": provider,
        "status": "connected",
        "account_label": str(probe["account_label"]),
        "metadata": dict(probe.get("metadata") or {}),
    }


def disconnect_provider(*, user_id: str, provider: str) -> None:
    if provider not in PROVIDERS:
        raise ValueError("Fournisseur non pris en charge.")
    try:
        supabase.table("oria_plugin_connections").delete().eq(
            "user_id", user_id
        ).eq("provider", provider).execute()
    except Exception as exc:
        raise PluginConfigurationError(
            "Impossible de supprimer la connexion du fournisseur."
        ) from exc


def frontend_plugins_url(**params: str) -> str:
    base = os.getenv("ORIA_PLUGINS_FRONTEND_URL", "").strip().rstrip("/")
    if not base.startswith("https://"):
        raise PluginConfigurationError(
            "L'adresse publique du frontend ORIA Plugins n'est pas configurée en HTTPS."
        )
    query = urlencode(params)
    return f"{base}/settings/plugins/mcp" + (f"?{query}" if query else "")

def mark_connection_status(*, user_id: str, provider: str, status: str) -> None:
    if provider not in PROVIDERS or status not in {"error", "reauth_required"}:
        return
    try:
        supabase.table("oria_plugin_connections").update(
            {"status": status, "updated_at": _utcnow().isoformat()}
        ).eq("user_id", user_id).eq("provider", provider).execute()
    except Exception:
        # Status telemetry must never mask the original provider error.
        return
