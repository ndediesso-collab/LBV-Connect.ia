"""Local tool-calling loop for ORIA Plugins over OpenRouter Chat Completions.

Every provider response is metered and aggregated before ORIA settles credits.
Tools execute server-side through the existing allowlisted, audited read-only executor.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from app.services.oria_plugin_tools import (
    OriaPluginToolExecutor, MAX_PLUGIN_TOOL_RESULT_CHARS,
)
from app.services.provider_usage_adapter import ProviderUsageError, normalize_provider_usage
from app.services.token_billing_service import OpenRouterTokenBillingService

MAX_PROVIDER_ROUNDS = 3
MAX_TOOL_CALLS = OriaPluginToolExecutor.MAX_CALLS_PER_TURN
MAX_ARGUMENT_CHARS = 12_000
MAX_TOOL_RESULT_CHARS = MAX_PLUGIN_TOOL_RESULT_CHARS
# Collaboratif persists answers in a 4k field; keep a safety margin here too.
MAX_FINAL_CHARS = 3_800


def execute_openrouter_plugin_chat(
    service: Any, *, user_id: str, model: str, message: str,
    pack_id: str, oria_model: str,
    history: Sequence[Mapping[str, Any]] | None = None,
    reasoning_mode: str = "balanced", max_completion_tokens: int = 2_048,
) -> dict[str, Any] | None:
    """Execute up to three paid provider rounds for one user's connected plugins."""
    from app.services.openrouter_chat_service import (
        MAX_RESPONSE_BYTES, OpenRouterBillingUncertainError,
        _dedupe_citations, _citations_from,
    )

    executor = OriaPluginToolExecutor(user_id)
    tools = executor.tools_for_openrouter_message(
        message, model=model, pack_id=pack_id, oria_model=oria_model,
    )
    if not tools:
        return None

    payload = service.build_request(
        model=model, message=message, web=False, attachments=None, history=history,
        reasoning_mode=reasoning_mode, visual_mode=False, artifact_types=(),
        stream=False, max_completion_tokens=max_completion_tokens,
    )
    payload["tools"] = tools
    payload["tool_choice"] = "required"
    payload["parallel_tool_calls"] = True
    allowed_names = {
        str(tool.get("function", {}).get("name"))
        for tool in tools if isinstance(tool.get("function"), Mapping)
    }

    provider_results: list[dict[str, Any]] = []
    citations: list[dict[str, str]] = []
    call_count = 0
    final_text = ""
    final_model = model
    finish_reason: str | None = None

    for round_index in range(MAX_PROVIDER_ROUNDS):
        with service._request(payload) as response:
            try:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            except (OSError, TimeoutError) as exc:
                raise OpenRouterBillingUncertainError(
                    "Réponse OpenRouter interrompue pendant l'appel d'un plugin."
                ) from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise OpenRouterBillingUncertainError(
                "Réponse OpenRouter trop volumineuse pendant l'appel d'un plugin."
            )
        try:
            body = json.loads(raw)
        except (ValueError, UnicodeError) as exc:
            raise OpenRouterBillingUncertainError(
                "Réponse OpenRouter invalide pendant l'appel d'un plugin."
            ) from exc
        if not isinstance(body, Mapping) or body.get("error") is not None:
            raise OpenRouterBillingUncertainError(
                "Réponse OpenRouter incomplète pendant l'appel d'un plugin."
            )

        request_id = str(body.get("id") or "").strip()
        final_model = str(body.get("model") or model)
        if not request_id or len(request_id) > 256:
            raise OpenRouterBillingUncertainError(
                "Identifiant OpenRouter absent pendant l'appel d'un plugin."
            )
        choice = service._extract_choice(body)
        assistant = choice.get("message")
        if not isinstance(assistant, Mapping):
            raise OpenRouterBillingUncertainError(
                "Message OpenRouter absent pendant l'appel d'un plugin."
            )
        try:
            normalized = normalize_provider_usage(
                provider="openrouter", usage=body.get("usage"),
                request_id=request_id, model=final_model,
            )
        except ProviderUsageError as exc:
            raise OpenRouterBillingUncertainError(
                "Usage OpenRouter impossible à vérifier pendant l'appel d'un plugin."
            ) from exc
        if normalized.reported_cost_usd is not None and normalized.reported_cost_usd <= 0:
            raise OpenRouterBillingUncertainError(
                "Coût OpenRouter nul ou invalide pendant l'appel d'un plugin."
            )
        provider_results.append({
            "message": str(assistant.get("content") or ""),
            "model": final_model,
            "response_id": request_id,
            "provider_usage": normalized.to_dict(),
            "provider_cost_usd": (
                str(normalized.reported_cost_usd)
                if normalized.reported_cost_usd is not None else None
            ),
            "web_search_calls": normalized.web_search_requests or 0,
        })
        citations.extend(_citations_from(body))
        citations.extend(_citations_from(assistant))
        finish_reason = str(choice.get("finish_reason") or "") or None

        tool_calls = assistant.get("tool_calls")
        if not isinstance(tool_calls, list) or not tool_calls:
            final_text = (
                "Le modèle sélectionné n'a pas exécuté l'outil ORIA demandé. "
                "Réessaie avec un modèle compatible avec les plugins."
                if round_index == 0
                else str(assistant.get("content") or "").strip()
            )
            break
        if round_index == MAX_PROVIDER_ROUNDS - 1:
            final_text = (
                "La limite de consultations externes a été atteinte. "
                "Précise ta demande pour poursuivre."
            )
            break
        if len(tool_calls) > MAX_TOOL_CALLS - call_count:
            final_text = "La demande dépasse la limite de consultations externes autorisées par ORIA."
            break

        assistant_message: dict[str, Any] = {"role": "assistant", "tool_calls": []}
        if isinstance(assistant.get("content"), str) and assistant.get("content"):
            assistant_message["content"] = assistant["content"]
        # OpenRouter may require the exact reasoning_details when continuing
        # a tool-call turn (notably for reasoning-enabled Claude/Gemini routes).
        reasoning_details = assistant.get("reasoning_details")
        if isinstance(reasoning_details, list) and reasoning_details:
            assistant_message["reasoning_details"] = reasoning_details
        outputs: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for item in tool_calls:
            if not isinstance(item, Mapping):
                continue
            call_id = str(item.get("id") or "").strip()
            function = item.get("function")
            if not call_id or call_id in seen_ids or not isinstance(function, Mapping):
                raise OpenRouterBillingUncertainError(
                    "Appel d'outil OpenRouter mal formé ; rapprochement requis."
                )
            seen_ids.add(call_id)
            name = str(function.get("name") or "")
            raw_args = function.get("arguments", "{}")
            if name not in allowed_names:
                result = {"success": False, "error": "Outil non autorisé pour cette demande."}
            elif not isinstance(raw_args, str) or len(raw_args) > MAX_ARGUMENT_CHARS:
                result = {"success": False, "error": "Arguments d'outil invalides ou trop volumineux."}
            else:
                try:
                    args = json.loads(raw_args)
                except (ValueError, TypeError):
                    args = None
                result = (
                    executor.execute(name, args) if isinstance(args, dict)
                    else {"success": False, "error": "Les arguments de l'outil doivent être un objet JSON."}
                )
            content = json.dumps(result, ensure_ascii=False, default=str)
            if len(content) > MAX_TOOL_RESULT_CHARS:
                content = json.dumps({
                    "success": False, "error": "Résultat trop volumineux ; affine la recherche."
                }, ensure_ascii=False)
            assistant_message["tool_calls"].append({
                "id": call_id, "type": "function",
                "function": {
                    "name": name,
                    "arguments": raw_args if isinstance(raw_args, str) else "{}",
                },
            })
            outputs.append({"role": "tool", "tool_call_id": call_id, "content": content})
            call_count += 1

        if not assistant_message["tool_calls"]:
            raise OpenRouterBillingUncertainError(
                "OpenRouter a retourné des appels d'outils invalides ; rapprochement requis."
            )
        payload["messages"].append(assistant_message)
        payload["messages"].extend(outputs)
        payload["tool_choice"] = "auto"

    if not provider_results:
        raise OpenRouterBillingUncertainError("Aucun relevé d'usage OpenRouter reçu.")
    try:
        bill = OpenRouterTokenBillingService.calculate_many(provider_results)
    except Exception as exc:
        raise OpenRouterBillingUncertainError(
            "Coût ou usage OpenRouter non rapproché après l'exécution d'un plugin."
        ) from exc

    # Keep every upstream request ID auditable in the existing text field.
    aggregate_id = json.dumps(list(bill.request_ids), separators=(",", ":"))
    usage = {
        "input_tokens": bill.input_tokens,
        "output_tokens": bill.output_tokens,
        "cached_input_tokens": bill.cached_input_tokens,
        "cache_write_tokens": bill.cache_write_tokens,
        "reasoning_tokens": bill.reasoning_tokens,
        "total_tokens": bill.total_tokens,
    }
    provider_usage = {
        "provider": "openrouter", "model": bill.model, "request_id": aggregate_id,
        **usage,
        "web_search_requests": bill.web_search_calls,
        "reported_cost_usd": str(bill.total_cost_usd),
        "reconciliation_required": False,
        "source_request_ids": list(bill.request_ids),
    }
    return {
        "message": final_text[:MAX_FINAL_CHARS],
        "model": bill.model,
        "response_id": aggregate_id,
        "request_ids": list(bill.request_ids),
        "finish_reason": finish_reason,
        "usage": usage,
        "provider_usage": provider_usage,
        "provider_cost_usd": str(bill.total_cost_usd),
        "web_search_calls": bill.web_search_calls or 0,
        "citations": list(_dedupe_citations(citations)),
        "plugin_tool_flow": True,
    }
