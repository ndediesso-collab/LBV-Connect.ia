from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.route.ai import _authenticate_chat_user
from app.services.oria_plugins_service import (
    PluginConfigurationError,
    PluginCredentialError,
    PluginReauthenticationRequired,
    complete_oauth_callback,
    connect_render,
    create_oauth_authorization_url,
    disconnect_provider,
    frontend_plugins_url,
    list_connections,
    mark_connection_status,
    test_connection,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/plugins", tags=["ORIA Plugins"])

Provider = Literal["google", "github", "supabase", "render"]
OAuthProvider = Literal["google", "github", "supabase"]


class RenderConnectionPayload(BaseModel):
    api_key: str = Field(min_length=20, max_length=4096)


def _user_id(
    user_id: str | None,
    authorization: str | None,
) -> str:
    return _authenticate_chat_user(
        user_id=user_id,
        authorization=authorization,
    )


def _raise_plugin_error(exc: Exception) -> None:
    if isinstance(exc, PluginConfigurationError):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if isinstance(exc, PluginReauthenticationRequired):
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if isinstance(exc, PluginCredentialError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.exception("ORIA Plugins operation failed", exc_info=exc)
    raise HTTPException(
        status_code=503,
        detail="Le service de connexion ORIA Plugins est momentanément indisponible.",
    ) from exc


@router.get("/connections")
def get_plugin_connections(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        return {"success": True, "connections": list_connections(user_id=uid)}
    except Exception as exc:
        _raise_plugin_error(exc)


@router.post("/{provider}/oauth/start")
def start_plugin_oauth(
    provider: OAuthProvider,
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        authorization_url = create_oauth_authorization_url(
            user_id=uid,
            provider=provider,
        )
        return {"success": True, "authorization_url": authorization_url}
    except Exception as exc:
        _raise_plugin_error(exc)


@router.get("/oauth/{provider}/callback")
def plugin_oauth_callback(
    provider: OAuthProvider,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    if error:
        # Log only the provider and the presence of a denial; never echo the
        # provider-supplied query value or any OAuth code/state into logs.
        logger.warning(
            "ORIA Plugins OAuth authorization denied provider=%s",
            provider,
        )
        return RedirectResponse(
            frontend_plugins_url(status="error", provider=provider, reason="authorization_denied"),
            status_code=303,
        )
    if not code or not state:
        return RedirectResponse(
            frontend_plugins_url(status="error", provider=provider, reason="invalid_callback"),
            status_code=303,
        )

    try:
        complete_oauth_callback(provider=provider, code=code, state=state)
        return RedirectResponse(
            frontend_plugins_url(status="connected", provider=provider),
            status_code=303,
        )
    except Exception as exc:
        # The callback intentionally keeps the browser response generic.
        # The traceback is server-side only and lets us distinguish token
        # exchange, PKCE, provider identity and vault persistence failures.
        # OAuth code, state, access tokens and client secrets are never logged.
        logger.exception(
            "ORIA Plugins OAuth callback failed provider=%s error_type=%s",
            provider,
            type(exc).__name__,
        )
        return RedirectResponse(
            frontend_plugins_url(status="error", provider=provider, reason="connection_failed"),
            status_code=303,
        )


@router.post("/render/connect")
def connect_render_plugin(
    payload: RenderConnectionPayload,
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        connect_render(user_id=uid, api_key=payload.api_key)
        return {
            "success": True,
            "connection": {
                "provider": "render",
                "status": "connected",
                "account_label": "Clé API Render",
            },
        }
    except Exception as exc:
        _raise_plugin_error(exc)


@router.post("/{provider}/test")
def test_plugin_connection(
    provider: Provider,
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        result = test_connection(user_id=uid, provider=provider)
        return {"success": True, "connection": result}
    except Exception as exc:
        status = "error"
        if isinstance(exc, PluginReauthenticationRequired):
            status = "reauth_required"
        mark_connection_status(user_id=uid, provider=provider, status=status)
        _raise_plugin_error(exc)


@router.delete("/{provider}")
def disconnect_plugin(
    provider: Provider,
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        disconnect_provider(user_id=uid, provider=provider)
        return {"success": True, "disconnected": provider}
    except Exception as exc:
        _raise_plugin_error(exc)
