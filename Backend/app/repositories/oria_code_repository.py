"""Owner-scoped persistence for ORIA Code projects, tasks and versions.

All reads and writes include the authenticated owner in the SQL filter. The
backend currently uses a privileged Supabase client, so RLS alone is not
considered an authorization boundary.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

class OriaCodeRepositoryError(RuntimeError):
    """Supabase persistence failure for ORIA Code."""


class OriaCodeRepository:
    PROJECTS = "oria_code_projects"
    TASKS = "oria_code_tasks"
    VERSIONS = "oria_code_versions"

    PROJECT_EDITABLE_FIELDS = frozenset({"name", "description", "status", "archived_at", "updated_at"})

    def __init__(self, client: Any | None = None):
        if client is None:
            from app.core.supabase import supabase as default_supabase
            client = default_supabase
        self.client = client

    @staticmethod
    def _uuid(value: str | UUID, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError(f"{label} doit être un UUID valide.") from exc

    @staticmethod
    def _rows(response: Any) -> list[dict[str, Any]]:
        data = response.get("data") if isinstance(response, dict) else getattr(response, "data", None)
        if isinstance(data, dict):
            return [data]
        if isinstance(data, (list, tuple)):
            return [row for row in data if isinstance(row, dict)]
        return []

    @staticmethod
    def _execute(query: Any, operation: str) -> list[dict[str, Any]]:
        try:
            response = query.execute()
            error = response.get("error") if isinstance(response, dict) else getattr(response, "error", None)
            if error:
                raise OriaCodeRepositoryError(f"Supabase a refusé l'opération {operation}.")
            return OriaCodeRepository._rows(response)
        except OriaCodeRepositoryError:
            raise
        except Exception as exc:
            # Do not leak raw database errors, SQL, or other tenant data.
            raise OriaCodeRepositoryError(f"Échec de persistance ORIA Code ({operation}).") from exc

    def list_projects(self, user_id: str, *, include_archived: bool = False) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "user_id")
        query = self.client.table(self.PROJECTS).select("*").eq("user_id", owner)
        if not include_archived:
            query = query.is_("archived_at", "null")
        query = query.order("updated_at", desc=True)
        return self._execute(query, "list_projects")

    def create_project(self, user_id: str, *, name: str, description: str | None = None) -> dict[str, Any]:
        owner = self._uuid(user_id, "user_id")
        payload = {
            "user_id": owner,
            "name": name,
            "description": description,
            "status": "active",
        }
        rows = self._execute(self.client.table(self.PROJECTS).insert(payload).select("*"), "create_project")
        if not rows:
            raise OriaCodeRepositoryError("La base n'a pas confirmé la création du projet.")
        row = rows[0]
        if str(row.get("user_id")) != owner:
            raise OriaCodeRepositoryError("La base a retourné un projet avec un propriétaire incohérent.")
        return row

    def get_project(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        query = (self.client.table(self.PROJECTS).select("*")
                 .eq("id", project).eq("user_id", owner).limit(1))
        rows = self._execute(query, "get_project")
        return rows[0] if rows else None

    def update_project(self, user_id: str, project_id: str, values: dict[str, Any]) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        if not isinstance(values, dict) or not values or not set(values).issubset(self.PROJECT_EDITABLE_FIELDS):
            raise ValueError("Champs de modification du projet non autorisés.")
        payload = {**values, "updated_at": datetime.now(timezone.utc).isoformat()}
        query = (self.client.table(self.PROJECTS).update(payload)
                 .eq("id", project).eq("user_id", owner).select("*"))
        rows = self._execute(query, "update_project")
        return rows[0] if rows else None

    def create_task(
        self,
        user_id: str,
        project_id: str,
        *,
        prompt: str,
        request_key: str,
    ) -> tuple[dict[str, Any], bool]:
        """Insert a queued task, returning an existing owner-scoped idempotent task when present."""
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        owned_project = self.get_project(owner, project)
        if owned_project is None or owned_project.get("status") == "archived":
            return None, False  # type: ignore[return-value]

        def find_existing():
            query = (self.client.table(self.TASKS).select("*")
                     .eq("user_id", owner).eq("request_key", request_key).limit(1))
            return self._execute(query, "find_idempotent_task")

        existing = find_existing()
        if existing:
            row = existing[0]
            if str(row.get("project_id")) != project:
                raise ValueError("Cette clé d'idempotence est déjà utilisée pour un autre projet.")
            return row, False

        payload = {
            "user_id": owner,
            "project_id": project,
            "prompt": prompt,
            "request_key": request_key,
            "status": "queued",
        }
        try:
            rows = self._execute(self.client.table(self.TASKS).insert(payload).select("*"), "create_task")
        except OriaCodeRepositoryError:
            # A concurrent duplicate may win after our idempotency lookup.
            retry = find_existing()
            if retry and str(retry[0].get("project_id")) == project:
                return retry[0], False
            raise
        if not rows:
            raise OriaCodeRepositoryError("La base n'a pas confirmé la création de la tâche.")
        row = rows[0]
        if str(row.get("user_id")) != owner or str(row.get("project_id")) != project:
            raise OriaCodeRepositoryError("La base a retourné une tâche avec une propriété incohérente.")
        return row, True

    def list_project_tasks(self, user_id: str, project_id: str) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        if self.get_project(owner, project) is None:
            return []
        query = (self.client.table(self.TASKS).select("*")
                 .eq("user_id", owner).eq("project_id", project)
                 .order("created_at", desc=True))
        return self._execute(query, "list_project_tasks")

    def get_task(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        task = self._uuid(task_id, "task_id")
        query = (self.client.table(self.TASKS).select("*")
                 .eq("user_id", owner).eq("id", task).limit(1))
        rows = self._execute(query, "get_task")
        return rows[0] if rows else None

    def cancel_task(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        task = self._uuid(task_id, "task_id")
        query = (self.client.table(self.TASKS).update({
                    "status": "cancelled",
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                })
                .eq("user_id", owner).eq("id", task)
                .in_("status", ["queued", "preparing", "running", "verifying", "saving"])
                .select("*"))
        rows = self._execute(query, "cancel_task")
        return rows[0] if rows else None
