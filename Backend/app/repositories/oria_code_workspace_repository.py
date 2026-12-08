"""Owner-scoped project/session persistence for ORIA Code workspaces."""
from __future__ import annotations

import re
from typing import Any
from uuid import UUID


class OriaCodeWorkspaceRepositoryError(RuntimeError):
    """Safe persistence error without database details."""


class OriaCodeWorkspaceRepository:
    TABLE = "oria_code_projects"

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
            raise ValueError(f"{label} doit être un UUID valide.") from exc

    @staticmethod
    def _rows(response: Any) -> list[dict[str, Any]]:
        data = response.get("data") if isinstance(response, dict) else getattr(response, "data", None)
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
                raise OriaCodeWorkspaceRepositoryError(f"Supabase a refusé {operation}.")
            return cls._rows(response)
        except OriaCodeWorkspaceRepositoryError:
            raise
        except Exception as exc:
            raise OriaCodeWorkspaceRepositoryError(f"Échec de persistance ORIA Code ({operation}).") from exc

    def get_project(self, user_id: str, project_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        query = (self.client.table(self.TABLE).select("*")
                 .eq("id", project).eq("user_id", owner).limit(1))
        rows = self._execute(query, "lecture du projet")
        return rows[0] if rows else None

    def save_session(self, user_id: str, project_id: str, session_id: str) -> dict[str, Any] | None:
        owner = self._uuid(user_id, "user_id")
        project = self._uuid(project_id, "project_id")
        session = str(session_id or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", session):
            raise ValueError("Identifiant de session OpenCode invalide.")
        query = (self.client.table(self.TABLE)
                 .update({"opencode_session_id": session})
                 .eq("id", project).eq("user_id", owner).select("*"))
        rows = self._execute(query, "enregistrement de session")
        return rows[0] if rows else None
