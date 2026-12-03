from __future__ import annotations

import hashlib
import secrets
from typing import Any, Mapping

from fastapi import HTTPException

from app.services.oria_assistant_customer_service import ensure_visitor_customer, _visitor_hash
from app.core.supabase import supabase


RECOVERY_ALPHABET = "BCDFGHJKLMNPQRSTVWXYZ23456789"
RECOVERY_CODE_LENGTH = 12
RECOVERY_TTL_MINUTES = 15
RECOVERY_MAX_ATTEMPTS = 5


def _object(data: Any) -> dict[str, Any]:
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise RuntimeError("ORIA Assistant identity recovery RPC returned an invalid object")
    return data


def _run_rpc(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    response = supabase.rpc(name, payload).execute()
    return _object(getattr(response, "data", None))


def _code_hash(code: str) -> str:
    normalized = "".join(str(code or "").upper().replace("-", "").split())
    if len(normalized) != RECOVERY_CODE_LENGTH or any(char not in RECOVERY_ALPHABET for char in normalized):
        raise HTTPException(422, "Code de récupération invalide.")
    return hashlib.sha256(normalized.encode("ascii")).hexdigest()


def _new_code() -> str:
    return "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))


def create_recovery_challenge(
    assistant: Mapping[str, Any],
    conversation_id: str,
    visitor_token: str,
) -> dict[str, Any]:
    if not str(assistant.get("commerce_business_id") or "").strip():
        raise HTTPException(409, "La récupération de fiche client n'est pas disponible pour cet assistant.")

    ensure_visitor_customer(assistant, conversation_id, visitor_token)
    code = _new_code()
    try:
        result = _run_rpc("oria_commerce_assistant_identity_recovery_create_v1", {
            "p_assistant_id": str(assistant["id"]),
            "p_conversation_id": str(conversation_id),
            "p_visitor_token_sha256": _visitor_hash(visitor_token),
            "p_code_hash": hashlib.sha256(code.encode("ascii")).hexdigest(),
        })
    except Exception as exc:
        if "Too many recovery requests" in str(exc):
            raise HTTPException(429, "Trop de codes de récupération demandés. Réessayez plus tard.") from exc
        raise HTTPException(503, "Impossible de préparer la récupération de cette fiche client.") from exc

    return {
        "success": True,
        "challenge_id": result.get("challenge_id"),
        "recovery_code": "-".join(code[index:index + 4] for index in range(0, len(code), 4)),
        "expires_at": result.get("expires_at"),
        "customer_id": result.get("customer_id"),
        "display_name": result.get("display_name"),
    }


def verify_recovery_challenge(
    assistant: Mapping[str, Any],
    conversation_id: str,
    visitor_token: str,
    challenge_id: str,
    recovery_code: str,
) -> dict[str, Any]:
    normalized_code = "".join(str(recovery_code or "").upper().split())
    code_hash = _code_hash(normalized_code)
    try:
        result = _run_rpc("oria_commerce_assistant_identity_recovery_verify_v1", {
            "p_assistant_id": str(assistant["id"]),
            "p_conversation_id": str(conversation_id),
            "p_visitor_token_sha256": _visitor_hash(visitor_token),
            "p_challenge_id": str(challenge_id),
            "p_code_hash": code_hash,
        })
    except Exception as exc:
        if "Recovery verification failed" in str(exc):
            raise HTTPException(401, "Le code de récupération est invalide ou expiré.") from exc
        raise HTTPException(503, "Impossible de vérifier ce code pour le moment.") from exc

    if result.get("success") is not True:
        raise HTTPException(401, "Le code de récupération est invalide ou expiré.")

    return {
        "success": True,
        "customer_id": result.get("customer_id"),
        "display_name": result.get("display_name"),
        "identity_recovered_at": result.get("identity_recovered_at"),
    }
