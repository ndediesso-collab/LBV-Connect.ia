from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.route.ai import _authenticate_chat_user
from app.services import oria_plugin_actions_service as action_approvals
from app.services.oria_plugin_actions_service import (
    PluginActionExecutionError,
    PluginActionExecutionUncertain,
    execute_claimed_action,
)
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
    allow_deploys: bool = False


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


@router.post("/github/write-scope/start")
def start_github_write_scope_upgrade(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        authorization_url = create_oauth_authorization_url(
            user_id=uid, provider="github",
            purpose="github_public_repo_write_upgrade",
        )
        return {"success": True, "authorization_url": authorization_url}
    except Exception as exc:
        _raise_plugin_error(exc)


@router.post("/supabase/write-scope/start")
def start_supabase_database_write_scope_upgrade(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        authorization_url = create_oauth_authorization_url(
            user_id=uid, provider="supabase",
            purpose="supabase_database_write_upgrade",
        )
        return {"success": True, "authorization_url": authorization_url}
    except Exception as exc:
        _raise_plugin_error(exc)


@router.post("/google/send-scope/start")
def start_gmail_send_scope_upgrade(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        authorization_url = create_oauth_authorization_url(
            user_id=uid,
            provider="google",
            purpose="gmail_send_scope_upgrade",
        )
        return {"success": True, "authorization_url": authorization_url}
    except Exception as exc:
        _raise_plugin_error(exc)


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
        # Keep only known OAuth error codes; never log provider descriptions,
        # authorization codes, state values or tokens.
        safe_error = error if error in {
            "access_denied", "invalid_request", "server_error",
            "temporarily_unavailable",
        } else "provider_error"
        logger.warning(
            "ORIA Plugins OAuth authorization denied provider=%s error=%s",
            provider,
            safe_error,
        )
        return RedirectResponse(
            frontend_plugins_url(status="error", provider=provider, reason="authorization_denied"),
            status_code=303,
        )
    if not code or not state:
        logger.warning(
            "ORIA Plugins OAuth callback incomplete provider=%s has_code=%s has_state=%s",
            provider,
            bool(code),
            bool(state),
        )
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
        # complete_oauth_callback logs the precise internal stage and traceback.
        # Keep the HTTP callback response generic and avoid duplicate traces.
        logger.warning(
            "ORIA Plugins OAuth callback redirected to error provider=%s error_type=%s",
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
        connect_render(user_id=uid, api_key=payload.api_key, allow_deploys=payload.allow_deploys)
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


def _raise_action_approval_error(exc: Exception) -> None:
    if isinstance(exc, action_approvals.PluginActionNotAvailable):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, PluginActionExecutionUncertain):
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if isinstance(exc, PluginActionExecutionError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, (ValueError,)):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if isinstance(exc, action_approvals.PluginActionConfigurationError):
        logger.exception("ORIA Plugins action approval store unavailable", exc_info=exc)
        raise HTTPException(
            status_code=503,
            detail="Le service de confirmation ORIA Plugins est momentanément indisponible.",
        ) from exc
    logger.exception("ORIA Plugins action approval failed", exc_info=exc)
    raise HTTPException(
        status_code=503,
        detail="La confirmation ORIA Plugins n'a pas pu être traitée.",
    ) from exc


@router.get("/actions/pending")
def get_pending_plugin_actions(
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    """List only the authenticated user's unexpired proposals."""
    uid = _user_id(user_id, authorization)
    try:
        return {
            "success": True,
            "actions": action_approvals.list_pending_actions(user_id=uid),
        }
    except Exception as exc:
        _raise_action_approval_error(exc)


@router.post("/actions/{action_id}/confirm")
def confirm_plugin_action(
    action_id: str,
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    """Explicit user confirmation followed by one atomic execution claim."""
    uid = _user_id(user_id, authorization)
    try:
        claimed = action_approvals.confirm_and_claim_pending_action(
            action_id=action_id,
            user_id=uid,
        )
        result = execute_claimed_action(action=claimed, user_id=uid)
        return {
            "success": True,
            "action": {
                "id": claimed["id"],
                "provider": claimed["provider"],
                "action_name": claimed["action_name"],
                "status": "succeeded",
            },
            "execution": "succeeded",
            "result": result,
        }
    except Exception as exc:
        _raise_action_approval_error(exc)


@router.post("/actions/{action_id}/cancel")
def cancel_plugin_action(
    action_id: str,
    user_id: str | None = Header(default=None, alias="user-id"),
    authorization: str | None = Header(default=None, alias="authorization"),
):
    uid = _user_id(user_id, authorization)
    try:
        action_approvals.cancel_pending_action(
            action_id=action_id,
            user_id=uid,
        )
        return {"success": True, "cancelled": True}
    except Exception as exc:
        _raise_action_approval_error(exc)
