from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.repositories.oria_code_repository import OriaCodeRepository
from app.services.oria_code_project_service import OriaCodeProjectService

OWNER_A = str(uuid4())
OWNER_B = str(uuid4())
PROJECT_A = str(uuid4())
PROJECT_B = str(uuid4())
TASK_A = str(uuid4())


class FakeResponse:
    def __init__(self, data):
        self.data = data
        self.error = None


class FakeQuery:
    def __init__(self, db, table):
        self.db = db
        self.table = table
        self.operation = "select"
        self.payload = None
        self.filters = []
        self.sort = None
        self.limit_value = None
        self.return_rows = False

    def select(self, *_args, **_kwargs):
        self.return_rows = True
        return self

    def insert(self, payload):
        self.operation = "insert"
        self.payload = deepcopy(payload)
        return self

    def update(self, payload):
        self.operation = "update"
        self.payload = deepcopy(payload)
        return self

    def eq(self, key, value):
        self.filters.append(("eq", key, value))
        return self

    def is_(self, key, value):
        self.filters.append(("is", key, value))
        return self

    def in_(self, key, values):
        self.filters.append(("in", key, tuple(values)))
        return self

    def order(self, key, desc=False):
        self.sort = (key, desc)
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def _matches(self, row):
        for kind, key, value in self.filters:
            if kind == "eq" and str(row.get(key)) != str(value):
                return False
            if kind == "is" and value == "null" and row.get(key) is not None:
                return False
            if kind == "in" and row.get(key) not in value:
                return False
        return True

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.operation == "insert":
            candidate = deepcopy(self.payload)
            candidate.setdefault("id", str(uuid4()))
            candidate.setdefault("created_at", datetime.now(timezone.utc).isoformat())
            candidate.setdefault("updated_at", datetime.now(timezone.utc).isoformat())
            if self.table == "oria_code_tasks":
                if any(r.get("user_id") == candidate["user_id"] and r.get("request_key") == candidate["request_key"] for r in rows):
                    raise RuntimeError("unique user request key")
            rows.append(candidate)
            return FakeResponse([deepcopy(candidate)] if self.return_rows else None)

        matches = [r for r in rows if self._matches(r)]
        if self.operation == "update":
            for row in matches:
                row.update(deepcopy(self.payload))
            matches = [deepcopy(r) for r in matches]
        else:
            matches = [deepcopy(r) for r in matches]
        if self.sort:
            key, desc = self.sort
            matches.sort(key=lambda r: str(r.get(key) or ""), reverse=desc)
        if self.limit_value is not None:
            matches = matches[:self.limit_value]
        return FakeResponse(matches)


class FakeSupabase:
    def __init__(self, projects=None, tasks=None):
        self.tables = {
            "oria_code_projects": deepcopy(projects or []),
            "oria_code_tasks": deepcopy(tasks or []),
            "oria_code_versions": [],
        }

    def table(self, name):
        return FakeQuery(self, name)


def project(project_id, owner_id, name="Projet", archived_at=None):
    return {
        "id": project_id,
        "user_id": owner_id,
        "name": name,
        "description": None,
        "status": "archived" if archived_at else "active",
        "archived_at": archived_at,
        "created_at": "2026-12-08T10:00:00+00:00",
        "updated_at": "2026-12-08T10:00:00+00:00",
    }


def test_repository_list_projects_always_filters_owner_and_archived_state():
    db = FakeSupabase([
        project(PROJECT_A, OWNER_A, "A"),
        project(PROJECT_B, OWNER_B, "B"),
        project(str(uuid4()), OWNER_A, "Archive", "2026-12-08T11:00:00+00:00"),
    ])
    rows = OriaCodeRepository(db).list_projects(OWNER_A)
    assert [r["name"] for r in rows] == ["A"]


def test_repository_get_project_never_returns_another_users_project():
    db = FakeSupabase([project(PROJECT_B, OWNER_B)])
    assert OriaCodeRepository(db).get_project(OWNER_A, PROJECT_B) is None


def test_service_returns_404_for_foreign_project_id():
    service = OriaCodeProjectService(OriaCodeRepository(FakeSupabase([project(PROJECT_B, OWNER_B)])))
    with pytest.raises(HTTPException) as error:
        service.get_project(OWNER_A, PROJECT_B)
    assert error.value.status_code == 404


def test_create_project_normalizes_values_and_binds_authenticated_owner():
    db = FakeSupabase()
    service = OriaCodeProjectService(OriaCodeRepository(db))
    row = service.create_project(OWNER_A, {"name": "  Site Oria  ", "description": "  MVP  "})
    assert row["name"] == "Site Oria"
    assert row["description"] == "MVP"
    assert row["user_id"] == OWNER_A


@pytest.mark.parametrize("name", ["", "A", " " * 3, "N" * 81])
def test_create_project_rejects_invalid_name(name):
    service = OriaCodeProjectService(OriaCodeRepository(FakeSupabase()))
    with pytest.raises(HTTPException) as error:
        service.create_project(OWNER_A, {"name": name})
    assert error.value.status_code == 422


def test_archive_and_restore_are_owner_scoped_soft_state_changes():
    db = FakeSupabase([project(PROJECT_A, OWNER_A)])
    service = OriaCodeProjectService(OriaCodeRepository(db))
    archived = service.archive_project(OWNER_A, PROJECT_A)
    assert archived["status"] == "archived"
    assert archived["archived_at"]
    restored = service.archive_project(OWNER_A, PROJECT_A, archived=False)
    assert restored["status"] == "active"
    assert restored["archived_at"] is None


def test_create_task_requires_owned_project_and_starts_queued():
    db = FakeSupabase([project(PROJECT_A, OWNER_A)])
    service = OriaCodeProjectService(OriaCodeRepository(db))
    task, created = service.create_task(OWNER_A, PROJECT_A, "Créer une landing page", "request-0001")
    assert created is True
    assert task["user_id"] == OWNER_A
    assert task["project_id"] == PROJECT_A
    assert task["status"] == "queued"


def test_task_creation_is_idempotent_for_same_owner_and_key():
    db = FakeSupabase([project(PROJECT_A, OWNER_A)])
    service = OriaCodeProjectService(OriaCodeRepository(db))
    first, created_first = service.create_task(OWNER_A, PROJECT_A, "Créer le site", "request-0002")
    second, created_second = service.create_task(OWNER_A, PROJECT_A, "Créer le site", "request-0002")
    assert created_first is True
    assert created_second is False
    assert first["id"] == second["id"]
    assert len(db.tables["oria_code_tasks"]) == 1


def test_task_idempotency_key_cannot_be_reused_for_another_project():
    db = FakeSupabase([project(PROJECT_A, OWNER_A), project(PROJECT_B, OWNER_A)])
    service = OriaCodeProjectService(OriaCodeRepository(db))
    service.create_task(OWNER_A, PROJECT_A, "Créer le site", "request-0003")
    with pytest.raises(HTTPException) as error:
        service.create_task(OWNER_A, PROJECT_B, "Autre demande", "request-0003")
    assert error.value.status_code == 422


def test_user_cannot_create_task_for_foreign_project():
    db = FakeSupabase([project(PROJECT_B, OWNER_B)])
    service = OriaCodeProjectService(OriaCodeRepository(db))
    with pytest.raises(HTTPException) as error:
        service.create_task(OWNER_A, PROJECT_B, "Voir les fichiers d'un autre", "request-0004")
    assert error.value.status_code == 404
    assert db.tables["oria_code_tasks"] == []


def test_get_task_is_owner_scoped():
    foreign_task = {
        "id": TASK_A, "user_id": OWNER_B, "project_id": PROJECT_B,
        "request_key": "request-0005", "prompt": "private", "status": "queued",
    }
    service = OriaCodeProjectService(OriaCodeRepository(FakeSupabase(tasks=[foreign_task])))
    with pytest.raises(HTTPException) as error:
        service.get_task(OWNER_A, TASK_A)
    assert error.value.status_code == 404


def test_task_prompt_and_uuid_validation():
    service = OriaCodeProjectService(OriaCodeRepository(FakeSupabase([project(PROJECT_A, OWNER_A)])))
    with pytest.raises(HTTPException) as error:
        service.create_task(OWNER_A, PROJECT_A, "   ", "request-0006")
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        service.get_project(OWNER_A, "not-a-uuid")
    assert error.value.status_code == 422


def test_archived_project_rejects_new_tasks():
    archived = project(PROJECT_A, OWNER_A, archived_at="2026-12-08T11:00:00+00:00")
    service = OriaCodeProjectService(OriaCodeRepository(FakeSupabase([archived])))
    with pytest.raises(HTTPException) as error:
        service.create_task(OWNER_A, PROJECT_A, "Continuer le projet", "request-0007")
    assert error.value.status_code == 409


def test_cancel_task_does_not_cancel_another_owners_task():
    foreign_task = {
        "id": TASK_A, "user_id": OWNER_B, "project_id": PROJECT_B,
        "request_key": "request-0008", "prompt": "private", "status": "queued",
    }
    db = FakeSupabase(tasks=[foreign_task])
    service = OriaCodeProjectService(OriaCodeRepository(db))
    with pytest.raises(HTTPException) as error:
        service.cancel_task(OWNER_A, TASK_A)
    assert error.value.status_code == 404
    assert db.tables["oria_code_tasks"][0]["status"] == "queued"
