"""Owner-scoped persistence for Runtime execution events."""
from __future__ import annotations

from typing import Any
from uuid import UUID


class OriaCodeRuntimeEventRepositoryError(RuntimeError):
    pass


class OriaCodeRuntimeEventRepository:
    TABLE = "oria_code_runtime_events"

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
                raise OriaCodeRuntimeEventRepositoryError(f"Supabase a refusé {operation}.")
            return cls._rows(response)
        except OriaCodeRuntimeEventRepositoryError:
            raise
        except Exception as exc:
            raise OriaCodeRuntimeEventRepositoryError(f"Échec de persistance Runtime ({operation}).") from exc

    def get_event(self, device_id: str, event_id: str) -> dict[str, Any] | None:
        device = self._uuid(device_id, "appareil")
        event = self._uuid(event_id, "événement")
        rows = self._execute(
            self.client.table(self.TABLE).select("*").eq("device_id", device).eq("event_id", event).limit(1),
            "lecture événement",
        )
        return rows[0] if rows else None

    def update_task_from_event(self, payload: dict[str, Any]) -> None:
        task_id = payload.get("task_id")
        project_id = payload.get("project_id")
        user_id = payload.get("user_id")
        event_type = str(payload.get("event_type") or "")
        event_payload = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
        if not task_id or not project_id or not user_id:
            return
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        values: dict[str, Any] = {"updated_at": now}
        if event_type == "started":
            values.update({"status": "running", "started_at": now})
        elif event_type == "progress":
            values["status"] = "running"
            summary = event_payload.get("message")
            if summary:
                values["result_summary"] = str(summary)[:2000]
        elif event_type == "completed":
            result = event_payload.get("result") if isinstance(event_payload.get("result"), dict) else {}
            summary = result.get("summary") or result.get("operation") or "Exécution terminée."
            values.update({"status": "completed", "result_summary": str(summary)[:2000], "error_code": None, "finished_at": now})
        elif event_type == "failed":
            result = event_payload.get("result") if isinstance(event_payload.get("result"), dict) else {}
            reason = event_payload.get("error") or result.get("error") or "runtime_execution_failed"
            values.update({"status": "failed", "error_code": "runtime_execution_failed", "result_summary": str(reason)[:2000], "finished_at": now})
        elif event_type == "action_required":
            values["status"] = "action_required"
        elif event_type == "cancelled":
            values.update({
                "status": "cancelled",
                "finished_at": now,
                "result_summary": str(event_payload.get("message") or "Tâche annulée.")[:2000],
                "error_code": None,
            })
        else:
            return
        query = (
            self.client.table("oria_code_tasks").update(values)
            .eq("id", self._uuid(task_id, "tâche"))
            .eq("project_id", self._uuid(project_id, "projet"))
            .eq("user_id", self._uuid(user_id, "utilisateur"))
        )
        # Runtime events may only advance active tasks. Delayed events from
        # a disconnected Runtime must never reopen a terminal task.
        query = query.in_(
            "status",
            ["queued", "preparing", "running", "verifying", "saving"],
        )
        self._execute(
            query.select("id"),
            "mise à jour état tâche Runtime",
        )


    def update_agent_plan_from_event(self, payload: dict[str, Any]) -> None:
        task_id = payload.get("task_id")
        project_id = payload.get("project_id")
        user_id = payload.get("user_id")
        event_type = str(payload.get("event_type") or "")
        if not task_id or not project_id or not user_id:
            return
        status = {"completed": "completed", "failed": "failed", "action_required": "failed", "cancelled": "failed"}.get(event_type)
        if not status:
            return
        self._execute(
            self.client.table("oria_code_agent_plans").update({"status": status})
            .eq("task_id", self._uuid(task_id, "tâche"))
            .eq("project_id", self._uuid(project_id, "projet"))
            .eq("user_id", self._uuid(user_id, "utilisateur"))
            .eq("status", "dispatched").select("id"),
            "mise à jour état plan agent",
        )

    def create_event(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        row = dict(payload)
        row["event_id"] = self._uuid(row.get("event_id"), "événement")
        row["device_id"] = self._uuid(row.get("device_id"), "appareil")
        row["user_id"] = self._uuid(row.get("user_id"), "utilisateur")
        if row.get("project_id"):
            row["project_id"] = self._uuid(row["project_id"], "projet")
        if row.get("task_id"):
            row["task_id"] = self._uuid(row["task_id"], "tâche")
        existing = self.get_event(row["device_id"], row["event_id"])
        if existing:
            comparable = ("user_id", "project_id", "task_id", "event_type", "payload", "signature")
            if any(existing.get(key) != row.get(key) for key in comparable):
                raise ValueError("Cette clé d'événement Runtime a déjà été utilisée avec un autre contenu.")
            return existing, False
        try:
            rows = self._execute(self.client.table(self.TABLE).insert(row).select("*"), "création événement")
            if rows:
                return rows[0], True
        except OriaCodeRuntimeEventRepositoryError:
            # A concurrent retry may have won the unique (device_id,event_id) insert.
            existing = self.get_event(row["device_id"], row["event_id"])
            if existing:
                comparable = ("user_id", "project_id", "task_id", "event_type", "payload", "signature")
                if any(existing.get(key) != row.get(key) for key in comparable):
                    raise ValueError("Conflit de clé d'événement Runtime.")
                return existing, False
            raise
        raise OriaCodeRuntimeEventRepositoryError("La base n'a pas confirmé l'événement Runtime.")


    def list_task_events(
        self, user_id: str, project_id: str, task_id: str, limit: int = 100
    ) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        task = self._uuid(task_id, "tâche")
        rows = self._execute(
            self.client.table(self.TABLE)
            .select("event_id,device_id,task_id,event_type,payload,created_at")
            .eq("user_id", owner)
            .eq("project_id", project)
            .eq("task_id", task)
            .order("created_at", desc=True)
            .limit(max(1, min(int(limit), 200))),
            "lecture chronologie tâche",
        )
        return list(reversed(rows))

    def get_device_for_task(
        self, user_id: str, project_id: str, task_id: str
    ) -> str | None:
        rows = self._execute(
            self.client.table(self.TABLE)
            .select("device_id,event_type,created_at")
            .eq("user_id", self._uuid(user_id, "utilisateur"))
            .eq("project_id", self._uuid(project_id, "projet"))
            .eq("task_id", self._uuid(task_id, "tâche"))
            .in_("event_type", ["started", "progress"])
            .order("created_at", desc=True)
            .limit(1),
            "recherche appareil actif pour tâche",
        )
        return str(rows[0].get("device_id")) if rows and rows[0].get("device_id") else None
