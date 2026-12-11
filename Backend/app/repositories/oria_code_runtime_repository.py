"""Persistence adapter for ORIA Code Runtime devices and durable messages."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID


class OriaCodeRuntimeRepositoryError(RuntimeError):
    """Safe persistence error without raw database details."""


class OriaCodeRuntimeRepository:
    ENROLLMENTS = "oria_code_runtime_enrollments"
    DEVICES = "oria_code_runtime_devices"
    MESSAGES = "oria_code_runtime_messages"

    def __init__(self, client: Any | None = None) -> None:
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
                raise OriaCodeRuntimeRepositoryError(f"Supabase a refusé {operation}.")
            return cls._rows(response)
        except OriaCodeRuntimeRepositoryError:
            raise
        except Exception as exc:
            raise OriaCodeRuntimeRepositoryError(f"Échec de persistance Runtime ({operation}).") from exc

    @classmethod
    def _execute_rpc(cls, query: Any, operation: str) -> Any:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                raise OriaCodeRuntimeRepositoryError(f"Supabase a refusé {operation}.")
            return cls._data(response)
        except OriaCodeRuntimeRepositoryError:
            raise
        except Exception as exc:
            raise OriaCodeRuntimeRepositoryError(f"Échec de persistance Runtime ({operation}).") from exc

    def create_enrollment(self, user_id: str, token_hash: str, expires_at: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        rows = self._execute(
            self.client.table(self.ENROLLMENTS).insert({
                "user_id": owner,
                "token_hash": token_hash,
                "expires_at": expires_at,
            }).select("id,user_id,expires_at,created_at"),
            "create_enrollment",
        )
        if not rows:
            raise OriaCodeRuntimeRepositoryError("La base n'a pas confirmé l'enrôlement.")
        if str(rows[0].get("user_id")) != owner:
            raise OriaCodeRuntimeRepositoryError("Propriétaire incohérent pour l'enrôlement.")
        return rows[0]

    def redeem_enrollment(
        self,
        *,
        token_hash: str,
        device_name: str,
        platform: str,
        runtime_version: str,
        public_key: str,
        key_fingerprint: str,
    ) -> dict[str, Any] | None:
        params = {
            "p_token_hash": token_hash,
            "p_device_name": device_name,
            "p_platform": platform,
            "p_runtime_version": runtime_version,
            "p_public_key": public_key,
            "p_key_fingerprint": key_fingerprint,
        }
        data = self._execute_rpc(
            self.client.rpc("oria_code_runtime_redeem_enrollment", params),
            "redeem_enrollment",
        )
        if isinstance(data, list):
            data = data[0] if data else None
        return data if isinstance(data, dict) else None

    def list_devices(self, user_id: str) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "utilisateur")
        query = (self.client.table(self.DEVICES)
                 .select("id,user_id,device_name,platform,runtime_version,status,created_at,last_seen_at,revoked_at,ack_cursor,next_cursor")
                 .eq("user_id", owner).order("created_at", desc=True))
        return self._execute(query, "list_devices")

    def get_device(self, device_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        device = self._uuid(device_id, "appareil")
        query = self.client.table(self.DEVICES).select("*").eq("id", device).limit(1)
        if user_id is not None:
            query = query.eq("user_id", self._uuid(user_id, "utilisateur"))
        rows = self._execute(query, "get_device")
        return rows[0] if rows else None

    def revoke_device(self, user_id: str, device_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "utilisateur")
        device = self._uuid(device_id, "appareil")
        rows = self._execute(
            self.client.table(self.DEVICES).update({
                "status": "revoked",
                "revoked_at": datetime.now(timezone.utc).isoformat(),
            })
            .eq("id", device).eq("user_id", owner).eq("status", "active")
            .select("id,user_id,status,revoked_at"),
            "revoke_device",
        )
        if rows:
            return rows[0]
        existing = self.get_device(device, owner)
        if existing and existing.get("status") == "revoked":
            return {"id": device, "user_id": owner, "status": "revoked", "revoked_at": existing.get("revoked_at")}
        return None

    def consume_nonce(self, device_id: str, nonce: str, expires_at: str) -> bool:
        data = self._execute_rpc(
            self.client.rpc("oria_code_runtime_consume_nonce", {
                "p_device_id": self._uuid(device_id, "appareil"),
                "p_nonce": nonce,
                "p_expires_at": expires_at,
            }),
            "consume_nonce",
        )
        if isinstance(data, (list, tuple)):
            data = data[0] if data else None
        if isinstance(data, dict):
            data = next(iter(data.values()), None)
        return data is True or data == "true" or data == 1

    def touch_device(self, device_id: str, user_id: str) -> bool:
        rows = self._execute(
            self.client.table(self.DEVICES).update({"last_seen_at": datetime.now(timezone.utc).isoformat()})
            .eq("id", self._uuid(device_id, "appareil"))
            .eq("user_id", self._uuid(user_id, "utilisateur"))
            .eq("status", "active").select("id"),
            "touch_device",
        )
        return bool(rows)

    def enqueue_message(
        self,
        *,
        message_id: str,
        device_id: str,
        user_id: str,
        project_id: str | None,
        message_type: str,
        payload: dict[str, Any],
        idempotency_key: str,
        signature: str,
    ) -> dict[str, Any]:
        params = {
            "p_message_id": self._uuid(message_id, "message"),
            "p_device_id": self._uuid(device_id, "appareil"),
            "p_user_id": self._uuid(user_id, "utilisateur"),
            "p_project_id": self._uuid(project_id, "projet") if project_id else None,
            "p_message_type": message_type,
            "p_payload": payload,
            "p_idempotency_key": idempotency_key,
            "p_signature": signature,
        }
        data = self._execute_rpc(
            self.client.rpc("oria_code_runtime_enqueue_message", params),
            "enqueue_message",
        )
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict):
            raise OriaCodeRuntimeRepositoryError("La base n'a pas confirmé le message Runtime.")
        return data

    def list_unacked_messages(
        self, device_id: str, user_id: str, *, after_sequence: int, limit: int = 50
    ) -> list[dict[str, Any]]:
        query = (self.client.table(self.MESSAGES)
                 .select("id,device_id,user_id,project_id,sequence,message_type,payload,signature,created_at")
                 .eq("device_id", self._uuid(device_id, "appareil"))
                 .eq("user_id", self._uuid(user_id, "utilisateur"))
                 .is_("acked_at", "null")
                 .gt("sequence", int(after_sequence))
                 .order("sequence").limit(max(1, min(int(limit), 100))))
        return self._execute(query, "list_unacked_messages")

    def get_device_for_task(
        self, user_id: str, project_id: str, task_id: str
    ) -> str | None:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        task = self._uuid(task_id, "tâche")
        query = (
            self.client.table(self.MESSAGES)
            .select("device_id,created_at")
            .eq("user_id", owner)
            .eq("project_id", project)
            .eq("message_type", "task")
            .contains("payload", {"task_id": task})
            .order("created_at", desc=True)
            .limit(1)
        )
        rows = self._execute(query, "get_device_for_task")
        return str(rows[0].get("device_id")) if rows and rows[0].get("device_id") else None

    def acknowledge_message(self, device_id: str, user_id: str, sequence: int) -> int:
        data = self._execute_rpc(
            self.client.rpc("oria_code_runtime_ack_message", {
                "p_device_id": self._uuid(device_id, "appareil"),
                "p_user_id": self._uuid(user_id, "utilisateur"),
                "p_sequence": int(sequence),
            }),
            "ack_message",
        )
        if isinstance(data, dict):
            value = data.get("ack_cursor")
        else:
            value = data
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise OriaCodeRuntimeRepositoryError("La base n'a pas confirmé le curseur Runtime.") from exc
