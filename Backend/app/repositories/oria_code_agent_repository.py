"""Persistence for the separate Oria Code wallet and reviewable agent plans."""
from __future__ import annotations

from typing import Any
from uuid import UUID


class OriaCodeAgentRepositoryError(RuntimeError):
    pass


class OriaCodeAgentRepository:
    WALLETS = "oria_code_wallets"
    PLANS = "oria_code_agent_plans"

    def __init__(self, client: Any | None = None):
        if client is None:
            from app.core.supabase import supabase as default_supabase
            client = default_supabase
        self.client = client

    @staticmethod
    def _uuid(value: str, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f"Identifiant {label} invalide.") from exc

    @staticmethod
    def _data(response: Any) -> Any:
        return response.get("data") if isinstance(response, dict) else getattr(response, "data", None)

    @classmethod
    def _rows(cls, response: Any) -> list[dict[str, Any]]:
        data = cls._data(response)
        if isinstance(data, dict):
            return [data]
        if isinstance(data, (list, tuple)):
            return [row for row in data if isinstance(row, dict)]
        return []

    @classmethod
    def _execute(cls, query: Any, operation: str) -> list[dict[str, Any]]:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                raise OriaCodeAgentRepositoryError(f"Supabase a refusé {operation}.")
            return cls._rows(response)
        except OriaCodeAgentRepositoryError:
            raise
        except Exception as exc:
            raise OriaCodeAgentRepositoryError(f"Échec de persistance Oria Code ({operation}).") from exc

    @classmethod
    def _rpc(cls, query: Any, operation: str) -> Any:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                message = str(error).lower()
                if "oria_code_insufficient_credits" in message:
                    raise OriaCodeInsufficientCreditsError()
                raise OriaCodeAgentRepositoryError(f"Supabase a refusé {operation}.")
            return cls._data(response)
        except OriaCodeInsufficientCreditsError:
            raise
        except OriaCodeAgentRepositoryError:
            raise
        except Exception as exc:
            message = str(exc).lower()
            if "oria_code_insufficient_credits" in message:
                raise OriaCodeInsufficientCreditsError() from exc
            raise OriaCodeAgentRepositoryError(f"Échec de persistance Oria Code ({operation}).") from exc

    def get_wallet(self, user_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        rows = self._execute(
            self.client.table(self.WALLETS).select("user_id,balance_credits,reserved_credits,total_credited,total_spent,updated_at")
            .eq("user_id", owner).limit(1),
            "lecture portefeuille Code",
        )
        if rows:
            return rows[0]
        return {
            "user_id": owner, "balance_credits": 0, "reserved_credits": 0,
            "total_credited": 0, "total_spent": 0, "updated_at": None,
        }

    def reserve(self, user_id: str, reservation_id: str, amount: int, metadata: dict[str, Any]) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        reference = self._uuid(reservation_id, "réservation")
        if type(amount) is not int or amount < 1:
            raise ValueError("Montant de réservation Code invalide.")
        result = self._rpc(self.client.rpc("oria_code_wallet_reserve", {
            "p_user_id": owner, "p_reservation_id": reference,
            "p_amount": amount, "p_metadata": metadata,
        }), "réservation crédits Code")
        if isinstance(result, list):
            result = result[0] if result else None
        if not isinstance(result, dict):
            raise OriaCodeAgentRepositoryError("La réservation Code n'a pas été confirmée.")
        return result

    def settle(self, user_id: str, reservation_id: str, actual_credits: int, api_cost_xaf: str, metadata: dict[str, Any]) -> dict[str, Any]:
        result = self._rpc(self.client.rpc("oria_code_wallet_settle", {
            "p_user_id": self._uuid(user_id, "utilisateur"),
            "p_reservation_id": self._uuid(reservation_id, "réservation"),
            "p_actual_credits": int(actual_credits),
            "p_api_cost_xaf": str(api_cost_xaf),
            "p_metadata": metadata,
        }), "règlement crédits Code")
        if isinstance(result, list):
            result = result[0] if result else None
        if not isinstance(result, dict):
            raise OriaCodeAgentRepositoryError("Le règlement Code n'a pas été confirmé.")
        return result

    def release(self, user_id: str, reservation_id: str, reason: str) -> dict[str, Any]:
        result = self._rpc(self.client.rpc("oria_code_wallet_release", {
            "p_user_id": self._uuid(user_id, "utilisateur"),
            "p_reservation_id": self._uuid(reservation_id, "réservation"),
            "p_reason": str(reason)[:200],
        }), "libération crédits Code")
        if isinstance(result, list):
            result = result[0] if result else None
        return result if isinstance(result, dict) else {"released": bool(result)}

    def mark_uncertain(self, user_id: str, reservation_id: str, reason: str) -> None:
        self._rpc(self.client.rpc("oria_code_wallet_mark_uncertain", {
            "p_user_id": self._uuid(user_id, "utilisateur"),
            "p_reservation_id": self._uuid(reservation_id, "réservation"),
            "p_reason": str(reason)[:200],
        }), "mise en rapprochement crédits Code")

    def get_plan_by_request(self, user_id: str, project_id: str, request_key: str) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table(self.PLANS).select("*")
            .eq("user_id", self._uuid(user_id, "utilisateur"))
            .eq("project_id", self._uuid(project_id, "projet"))
            .eq("request_key", str(request_key)).limit(1),
            "recherche plan par clé idempotente",
        )
        return rows[0] if rows else None

    def create_plan(self, *, user_id: str, project_id: str, request_key: str, prompt: str,
                    plan: dict[str, Any], plan_sha256: str, expires_at: str) -> tuple[dict[str, Any], bool]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        existing = self._execute(
            self.client.table(self.PLANS).select("*").eq("user_id", owner).eq("request_key", request_key).limit(1),
            "recherche plan idempotent",
        )
        if existing:
            return existing[0], False
        rows = self._execute(self.client.table(self.PLANS).insert({
            "user_id": owner, "project_id": project, "request_key": request_key,
            "prompt": prompt, "plan": plan, "plan_sha256": plan_sha256,
            "status": "pending_review", "expires_at": expires_at,
        }).select("*"), "création plan agent")
        if not rows:
            raise OriaCodeAgentRepositoryError("Le plan Oria Code n'a pas été enregistré.")
        return rows[0], True


    def get_latest_pending_plan(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table(self.PLANS).select("*")
            .eq("user_id", self._uuid(user_id, "utilisateur"))
            .eq("project_id", self._uuid(project_id, "projet"))
            .eq("status", "pending_review")
            .order("created_at", desc=True).limit(1),
            "lecture dernier plan en attente",
        )
        return rows[0] if rows else None

    def reset_plan_pending(self, user_id: str, project_id: str, plan_id: str, task_id: str) -> None:
        self._execute(
            self.client.table(self.PLANS).update({
                "status": "pending_review", "task_id": None, "device_id": None,
            }).eq("id", self._uuid(plan_id, "plan"))
              .eq("user_id", self._uuid(user_id, "utilisateur"))
              .eq("project_id", self._uuid(project_id, "projet"))
              .eq("task_id", self._uuid(task_id, "tâche"))
              .eq("status", "dispatched").select("id"),
            "annulation transmission plan agent",
        )

    def get_plan(self, user_id: str, project_id: str, plan_id: str) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table(self.PLANS).select("*")
            .eq("id", self._uuid(plan_id, "plan"))
            .eq("user_id", self._uuid(user_id, "utilisateur"))
            .eq("project_id", self._uuid(project_id, "projet")).limit(1),
            "lecture plan agent",
        )
        return rows[0] if rows else None

    def mark_plan_dispatched(self, user_id: str, project_id: str, plan_id: str, task_id: str, device_id: str) -> dict[str, Any] | None:
        rows = self._execute(
            self.client.table(self.PLANS).update({
                "status": "dispatched", "task_id": self._uuid(task_id, "tâche"),
                "device_id": self._uuid(device_id, "appareil"),
            }).eq("id", self._uuid(plan_id, "plan"))
              .eq("user_id", self._uuid(user_id, "utilisateur"))
              .eq("project_id", self._uuid(project_id, "projet"))
              .eq("status", "pending_review").select("*"),
            "validation application plan",
        )
        return rows[0] if rows else None


class OriaCodeInsufficientCreditsError(RuntimeError):
    def __init__(self):
        super().__init__("Crédits Oria Code insuffisants.")
        self.code = "insufficient_credits"
