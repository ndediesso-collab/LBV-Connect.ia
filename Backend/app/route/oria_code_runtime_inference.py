"""Runtime-authenticated, provider-aware inference gateway for OpenCode.

The Runtime never receives provider credentials. Oria resolves the active
provider/model, reserves Code credits, streams the response, then reconciles
the reservation against the provider's measured usage.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from openai import OpenAI

from app.repositories.oria_code_agent_repository import (
    OriaCodeAgentRepository,
    OriaCodeInsufficientCreditsError,
)
from app.repositories.oria_code_runtime_event_repository import (
    OriaCodeRuntimeEventRepository,
)
from app.services.oria_code_agent_service import OriaCodeAgentService
from app.services.oria_code_project_service import OriaCodeProjectService
from app.services.oria_code_provider_service import (
    CodeProviderConfigurationError,
    resolve_code_model,
)
from app.services.oria_code_runtime_service import OriaCodeRuntimeService
from app.services.provider_usage_adapter import (
    ProviderUsageError,
    normalize_provider_usage,
)
from app.services.token_billing_service import (
    OpenRouterTokenBillingService,
    TokenBillingError,
    TokenBillingService,
)

logger = logging.getLogger("oria_code.inference")
router = APIRouter(prefix="/oria-code", tags=["ORIA Code - Secure Inference"])

runtime_registry = OriaCodeRuntimeService()
agent_service = OriaCodeAgentService()
project_service = OriaCodeProjectService()
event_repository = OriaCodeRuntimeEventRepository()
wallet_repository = OriaCodeAgentRepository()

_ALLOWED_FIELDS = {
    "messages",
    "tools",
    "tool_choice",
    "parallel_tool_calls",
    "temperature",
    "top_p",
    "frequency_penalty",
    "presence_penalty",
    "stop",
    "seed",
    "response_format",
    "logit_bias",
    "user",
    "n",
}


def _as_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(exclude_none=True)
    return value if isinstance(value, dict) else {}


def _release_before_provider(owner: str, reservation_id: str, reason: str) -> None:
    try:
        wallet_repository.release(owner, reservation_id, reason)
    except Exception:
        logger.exception("Unable to release pre-provider Oria Code reservation.")


@router.post("/runtime/inference/v1/chat/completions")
async def opencode_chat_completions(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_oria_project_id: str | None = Header(default=None, alias="X-Oria-Project-ID"),
    x_oria_task_id: str | None = Header(default=None, alias="X-Oria-Task-ID"),
    x_oria_device_id: str | None = Header(default=None, alias="X-Oria-Device-ID"),
    x_oria_agent_id: str | None = Header(default=None, alias="X-Oria-Agent-ID"),
):
    if not authorization:
        raise HTTPException(401, "Authentification Runtime obligatoire.")
    token = authorization.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    device = runtime_registry.authenticate_access_token(token)
    owner = str(device.get("user_id") or "")
    device_id = str(device.get("id") or "")
    if not owner or not device_id or device_id != str(x_oria_device_id or ""):
        raise HTTPException(403, "L'appareil indiqué ne correspond pas au jeton Runtime.")
    if not x_oria_project_id or not x_oria_task_id:
        raise HTTPException(422, "Le contexte de mission Oria Code est obligatoire.")

    project_id = str(x_oria_project_id)
    task_id = str(x_oria_task_id)
    task = project_service.get_task(owner, task_id)
    if str(task.get("project_id") or "") != project_id:
        raise HTTPException(403, "La mission n'appartient pas à ce projet.")
    if str(task.get("status") or "") not in {"queued", "running"}:
        raise HTTPException(409, "Cette mission ne peut plus consommer de crédits.")

    # A valid device JWT alone is insufficient: this specific enrolled device
    # must have emitted the signed start/progress event for this task.
    try:
        task_device_id = event_repository.get_device_for_task(owner, project_id, task_id)
    except Exception as exc:
        raise HTTPException(503, "Impossible de vérifier l'appareil associé à la mission.") from exc
    if task_device_id != device_id:
        raise HTTPException(403, "Cet appareil n'est pas associé à l'exécution de cette mission.")

    try:
        pack_id = agent_service._active_pack_id(owner)
        selection = resolve_code_model(pack_id)
    except CodeProviderConfigurationError as exc:
        raise HTTPException(403, str(exc)) from exc

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > 8 * 1024 * 1024:
                raise HTTPException(413, "La requête OpenCode dépasse 8 Mo.")
        except ValueError as exc:
            raise HTTPException(400, "Taille de requête invalide.") from exc
    try:
        incoming = await request.json()
    except Exception as exc:
        raise HTTPException(400, "Corps JSON invalide.") from exc
    if not isinstance(incoming, dict) or incoming.get("stream") is not True:
        raise HTTPException(400, "La passerelle Oria exige une requête en streaming.")
    messages = incoming.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > 256:
        raise HTTPException(422, "Historique de conversation invalide.")
    # Tool schemas are part of the model input too; reserve against the
    # complete OpenCode context rather than messages alone.
    estimate_payload = {
        "messages": messages,
        "tools": incoming.get("tools", []),
        "tool_choice": incoming.get("tool_choice"),
    }
    try:
        encoded_context = json.dumps(
            estimate_payload, ensure_ascii=False, separators=(",", ":"), default=str
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Contexte OpenCode invalide.") from exc
    # Two characters per token is a conservative reservation estimate for
    # mixed natural-language and source-code context; settlement uses exact usage.
    estimated_input_tokens = max(1, (len(encoded_context) + 1) // 2)
    if estimated_input_tokens > 100_000:
        raise HTTPException(413, "Le contexte envoyé par OpenCode dépasse la limite Oria.")

    requested_output = incoming.get(
        "max_completion_tokens",
        incoming.get("max_tokens", 4096),
    )
    if (
        isinstance(requested_output, bool)
        or not isinstance(requested_output, int)
        or requested_output < 1
    ):
        raise HTTPException(422, "Limite de sortie invalide.")
    max_output_tokens = min(requested_output, 8192)

    try:
        if selection.provider.value == "openai":
            reserved_credits, reserved_api_cost = TokenBillingService.estimate_reservation(
                model=selection.oria_model,
                estimated_input_tokens=estimated_input_tokens,
                max_output_tokens=max_output_tokens,
                web_enabled=False,
                include_api_cost=True,
            )
        else:
            quote = OpenRouterTokenBillingService.estimate_reservation(
                provider_model=selection.api_model,
                estimated_input_tokens=estimated_input_tokens,
                max_output_tokens=max_output_tokens,
                web_enabled=False,
            )
            reserved_credits = quote.reserved_credits
            reserved_api_cost = quote.reserved_api_cost_xaf
    except TokenBillingError as exc:
        raise HTTPException(
            503, "Le tarif ou la réservation IA Oria Code n'est pas disponible."
        ) from exc

    reservation_id = str(uuid4())
    reservation_metadata = {
        "purpose": "oria_code_opencode_inference",
        "device_id": device_id,
        "project_id": project_id,
        "task_id": task_id,
        "agent_id": str(x_oria_agent_id or ""),
        "pack_id": pack_id,
        "provider": selection.provider.value,
        "oria_model": selection.oria_model,
        "api_model": selection.api_model,
        "estimated_input_tokens": estimated_input_tokens,
        "max_output_tokens": max_output_tokens,
        "reserved_api_cost_xaf": str(reserved_api_cost),
    }
    try:
        wallet_repository.reserve(
            owner, reservation_id, reserved_credits, reservation_metadata
        )
    except OriaCodeInsufficientCreditsError as exc:
        raise HTTPException(402, "Crédits Oria Code insuffisants.") from exc
    except Exception as exc:
        raise HTTPException(
            402, "Le portefeuille Oria Code n'a pas confirmé la réservation."
        ) from exc

    provider = selection.provider.value
    if provider == "openrouter":
        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        base_url = "https://openrouter.ai/api/v1"
    else:
        api_key = (
            os.getenv("OPENAI_KEY") or os.getenv("OPENAI_API_KEY") or ""
        ).strip()
        base_url = None
    if not api_key:
        _release_before_provider(owner, reservation_id, "provider_key_missing_before_request")
        raise HTTPException(
            503, "La clé du fournisseur IA sélectionné est absente du serveur."
        )

    client = OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=1200.0,
        max_retries=0,
    )
    provider_body = {
        key: incoming[key]
        for key in _ALLOWED_FIELDS
        if key in incoming
    }
    provider_body.update({
        "model": selection.api_model,
        "stream": True,
    })
    if provider == "openai":
        provider_body["max_completion_tokens"] = max_output_tokens
        provider_body["stream_options"] = {"include_usage": True}
    else:
        # OpenRouter's OpenAI-compatible streaming endpoint uses max_tokens.
        provider_body["max_tokens"] = max_output_tokens
        provider_body["extra_body"] = {"usage": {"include": True}}

    def stream_provider():
        usage: dict[str, Any] | None = None
        request_id: str | None = None
        actual_model = selection.api_model
        seen_chunk = False
        try:
            stream = client.chat.completions.create(**provider_body)
            for chunk in stream:
                chunk_data = _as_dict(chunk)
                if getattr(chunk, "id", None):
                    request_id = str(chunk.id)
                elif chunk_data.get("id"):
                    request_id = str(chunk_data["id"])
                if getattr(chunk, "model", None):
                    actual_model = str(chunk.model)
                elif chunk_data.get("model"):
                    actual_model = str(chunk_data["model"])
                raw_usage = getattr(chunk, "usage", None)
                if raw_usage is None:
                    raw_usage = chunk_data.get("usage")
                if raw_usage is not None:
                    usage = _as_dict(raw_usage)
                seen_chunk = True
                data = json.dumps(
                    chunk_data, ensure_ascii=False, separators=(",", ":"), default=str
                )
                yield f"data: {data}\n\n"

            if not usage:
                raise TokenBillingError("Le fournisseur n'a pas retourné l'usage final.")
            normalized = normalize_provider_usage(
                provider=provider,
                usage=usage,
                request_id=request_id,
                model=actual_model,
            )
            if provider == "openai":
                bill = TokenBillingService.calculate(
                    model=selection.oria_model,
                    usage=normalized.as_oria_usage(),
                )
                actual_credits = bill.credits
                actual_cost_xaf = bill.total_cost_xaf
                billing_metadata = {
                    **reservation_metadata,
                    "request_id": request_id,
                    "input_tokens": normalized.input_tokens,
                    "output_tokens": normalized.output_tokens,
                    "reasoning_tokens": normalized.reasoning_tokens,
                    "cached_input_tokens": normalized.cached_input_tokens,
                    "actual_api_cost_xaf": str(actual_cost_xaf),
                }
            else:
                if not request_id or normalized.reported_cost_usd is None:
                    raise TokenBillingError(
                        "Le coût ou l'identifiant de requête OpenRouter manque."
                    )
                bill = OpenRouterTokenBillingService.calculate({
                    "model": selection.api_model,
                    "response_id": request_id,
                    "provider_cost_usd": str(normalized.reported_cost_usd),
                    "provider_usage": normalized.to_dict(),
                })
                actual_credits = bill.credits
                actual_cost_xaf = bill.total_cost_xaf
                billing_metadata = {
                    **reservation_metadata,
                    "request_ids": list(bill.request_ids),
                    "input_tokens": bill.input_tokens,
                    "output_tokens": bill.output_tokens,
                    "reasoning_tokens": bill.reasoning_tokens,
                    "actual_api_cost_xaf": str(actual_cost_xaf),
                    "reported_cost_usd": str(bill.total_cost_usd),
                }

            if actual_credits > reserved_credits:
                raise TokenBillingError(
                    "La consommation réelle dépasse la réservation autorisée."
                )
            wallet_repository.settle(
                owner,
                reservation_id,
                actual_credits,
                str(actual_cost_xaf),
                billing_metadata,
            )
            yield "data: [DONE]\n\n"
        except GeneratorExit:
            try:
                wallet_repository.mark_uncertain(
                    owner, reservation_id, "runtime_disconnected_during_stream"
                )
            except Exception:
                logger.exception("Unable to mark disconnected Oria Code reservation uncertain.")
            raise
        except Exception as exc:
            try:
                wallet_repository.mark_uncertain(
                    owner,
                    reservation_id,
                    "provider_or_billing_uncertain:" + type(exc).__name__,
                )
            except Exception:
                logger.exception("Unable to mark Oria Code reservation uncertain.")
            logger.warning(
                "Oria Code inference failed: %s, chunks=%s",
                type(exc).__name__,
                seen_chunk,
            )
            error_data = json.dumps({
                "error": {
                    "message": (
                        "L'appel IA Oria Code n'a pas pu être rapproché. "
                        "La réservation reste en vérification."
                    ),
                    "type": "oria_inference_error",
                }
            })
            yield f"data: {error_data}\n\n"
            yield "data: [DONE]\n\n"
        finally:
            client.close()

    return StreamingResponse(
        stream_provider(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )
