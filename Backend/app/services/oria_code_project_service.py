"""Business rules for ORIA Code project and task records."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.repositories.oria_code_repository import OriaCodeRepository, OriaCodeRepositoryError


class OriaCodeProjectService:
    def __init__(self, repository: OriaCodeRepository | None = None):
        self.repository = repository or OriaCodeRepository()

    @staticmethod
    def _uuid(value: Any, label: str) -> str:
        try:
            return str(UUID(str(value)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise HTTPException(422, f"Identifiant {label} invalide.") from exc

    @staticmethod
    def _repo_call(call, *args, **kwargs):
        try:
            return call(*args, **kwargs)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OriaCodeRepositoryError as exc:
            raise HTTPException(503, "Le service ORIA Code est temporairement indisponible.") from exc

    def list_projects(self, user_id: str, *, include_archived: bool = False) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "utilisateur")
        return self._repo_call(self.repository.list_projects, owner, include_archived=include_archived)

    def create_project(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        name = str(payload.get("name") or "").strip()
        description = str(payload.get("description") or "").strip() or None
        if not 2 <= len(name) <= 80:
            raise HTTPException(422, "Le nom du projet doit contenir entre 2 et 80 caractères.")
        if description is not None and len(description) > 1000:
            raise HTTPException(422, "La description ne peut pas dépasser 1 000 caractères.")
        return self._repo_call(self.repository.create_project, owner, name=name, description=description)

    def get_project(self, user_id: str, project_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        row = self._repo_call(self.repository.get_project, owner, project)
        if row is None:
            raise HTTPException(404, "Projet introuvable.")
        return row

    def rename_project(self, user_id: str, project_id: str, name: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        clean_name = str(name or "").strip()
        if not 2 <= len(clean_name) <= 80:
            raise HTTPException(422, "Le nom du projet doit contenir entre 2 et 80 caractères.")
        row = self._repo_call(self.repository.update_project, owner, project, {"name": clean_name})
        if row is None:
            raise HTTPException(404, "Projet introuvable.")
        return row

    def archive_project(self, user_id: str, project_id: str, *, archived: bool = True) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        row = self._repo_call(
            self.repository.update_project,
            owner,
            project,
            {
                "status": "archived" if archived else "active",
                "archived_at": datetime.now(timezone.utc).isoformat() if archived else None,
            },
        )
        if row is None:
            raise HTTPException(404, "Projet introuvable.")
        return row

    def create_task(
        self,
        user_id: str,
        project_id: str,
        prompt: str,
        request_key: str | None,
    ) -> tuple[dict[str, Any], bool]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        project_row = self.get_project(owner, project)
        if project_row.get("status") == "archived":
            raise HTTPException(409, "Ce projet est archivé. Restaurez-le avant de créer une nouvelle tâche.")
        clean_prompt = str(prompt or "").strip()
        if not 1 <= len(clean_prompt) <= 8000:
            raise HTTPException(422, "La demande doit contenir entre 1 et 8 000 caractères.")
        key = str(request_key or uuid4()).strip()
        if not 8 <= len(key) <= 120 or not re.fullmatch(r"[A-Za-z0-9._:-]+", key):
            raise HTTPException(422, "Clé d'idempotence invalide.")
        result = self._repo_call(
            self.repository.create_task,
            owner,
            project,
            prompt=clean_prompt,
            request_key=key,
        )
        row, created = result
        if row is None:
            raise HTTPException(404, "Projet introuvable.")
        return row, created

    def list_tasks(self, user_id: str, project_id: str) -> list[dict[str, Any]]:
        owner = self._uuid(user_id, "utilisateur")
        project = self._uuid(project_id, "projet")
        self.get_project(owner, project)
        return self._repo_call(self.repository.list_project_tasks, owner, project)

    def get_task(self, user_id: str, task_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        task = self._uuid(task_id, "tâche")
        row = self._repo_call(self.repository.get_task, owner, task)
        if row is None:
            raise HTTPException(404, "Tâche introuvable.")
        return row

    def cancel_task(self, user_id: str, task_id: str) -> dict[str, Any]:
        owner = self._uuid(user_id, "utilisateur")
        task = self._uuid(task_id, "tâche")
        row = self._repo_call(self.repository.cancel_task, owner, task)
        if row is None:
            existing = self._repo_call(self.repository.get_task, owner, task)
            if existing is None:
                raise HTTPException(404, "Tâche introuvable.")
            raise HTTPException(409, "Cette tâche ne peut plus être interrompue.")
        return row
