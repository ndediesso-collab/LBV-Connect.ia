import sys
import types

import pytest
from fastapi import HTTPException

# Run without Supabase credentials.
if "app.core.supabase" not in sys.modules:
    core_module = types.ModuleType("app.core")
    core_module.__path__ = []
    supabase_module = types.ModuleType("app.core.supabase")
    supabase_module.supabase = object()
    sys.modules.setdefault("app.core", core_module)
    sys.modules["app.core.supabase"] = supabase_module

from app.services import oria_assistant_service as service


class Response:
    def __init__(self, data):
        self.data = data


class NegatedQuery:
    def __init__(self, query):
        self.query = query

    def is_(self, key, value):
        self.query.filters.append(("is_not", key, value))
        return self.query


class Query:
    def __init__(self, db, table):
        self.db = db
        self.table_name = table
        self.filters = []
        self.operation = "select"
        self.payload = {}
        self.maximum = None
        self.sorting = None

    def select(self, _fields):
        return self

    def update(self, payload):
        self.operation = "update"
        self.payload = dict(payload)
        return self

    def eq(self, key, value):
        self.filters.append(("eq", key, value))
        return self

    def is_(self, key, value):
        self.filters.append(("is", key, value))
        return self

    @property
    def not_(self):
        return NegatedQuery(self)

    def in_(self, key, values):
        self.filters.append(("in", key, set(values)))
        return self

    def order(self, key, desc=False):
        self.sorting = (key, bool(desc))
        return self

    def limit(self, maximum):
        self.maximum = maximum
        return self

    def _matches(self, row):
        for kind, key, value in self.filters:
            if kind == "eq" and str(row.get(key)) != str(value):
                return False
            if kind == "is" and value == "null" and row.get(key) is not None:
                return False
            if kind == "is_not" and value == "null" and row.get(key) is None:
                return False
            if kind == "in" and str(row.get(key)) not in value:
                return False
        return True

    def execute(self):
        rows = self.db.tables.setdefault(self.table_name, [])
        matched = [row for row in rows if self._matches(row)]
        if self.operation == "update":
            for row in matched:
                row.update(self.payload)
        if self.sorting:
            key, desc = self.sorting
            matched.sort(key=lambda row: str(row.get(key) or ""), reverse=desc)
        if self.maximum is not None:
            matched = matched[: self.maximum]
        return Response([dict(row) for row in matched])


class Database:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return Query(self, name)


def sample_db(archived_at=None, run_statuses=None):
    return Database({
        "oria_assistants": [{
            "id": "assistant-1",
            "owner_user_id": "owner-1",
            "name": "Assistant test",
            "slug": "assistant-test-original-slug",
            "is_public": True,
            "archived_at": archived_at,
            "created_at": "2026-11-01T10:00:00+00:00",
        }],
        "oria_assistant_runs": [
            {"id": f"run-{i}", "assistant_id": "assistant-1", "status": status}
            for i, status in enumerate(run_statuses or [])
        ],
        "oria_assistant_conversations": [{"id": "conversation-1", "assistant_id": "assistant-1"}],
        "oria_assistant_messages": [{"id": "message-1", "conversation_id": "conversation-1", "content": "Historique conservé"}],
        "oria_assistant_requests": [{"id": "request-1", "assistant_id": "assistant-1"}],
        "oria_assistant_sales": [{"id": "sale-1", "assistant_id": "assistant-1"}],
        "oria_assistant_commercial_reports": [{"id": "report-1", "assistant_id": "assistant-1"}],
    })


def test_owner_lists_separate_active_and_archived_assistants(monkeypatch):
    db = Database({"oria_assistants": [
        {"id": "active-1", "owner_user_id": "owner-1", "name": "Actif", "slug": "active", "archived_at": None},
        {"id": "archived-1", "owner_user_id": "owner-1", "name": "Archive", "slug": "archived", "archived_at": "2026-11-20T12:00:00+00:00"},
        {"id": "other-owner", "owner_user_id": "owner-2", "name": "Autre", "slug": "other", "archived_at": None},
    ]})
    monkeypatch.setattr(service, "supabase", db)
    active = service.list_owner_assistants("owner-1")
    archived = service.list_owner_archived_assistants("owner-1")
    assert [item["id"] for item in active] == ["active-1"]
    assert [item["id"] for item in archived] == ["archived-1"]


def test_legacy_delete_now_archives_and_preserves_child_data(monkeypatch):
    db = sample_db()
    monkeypatch.setattr(service, "supabase", db)
    service.delete_owner_assistant("owner-1", "assistant-1")
    assistant = db.tables["oria_assistants"][0]
    assert assistant["archived_at"] is not None
    assert assistant["id"] == "assistant-1"
    assert assistant["slug"] == "assistant-test-original-slug"
    assert assistant["is_public"] is True
    assert db.tables["oria_assistant_conversations"]
    assert db.tables["oria_assistant_messages"][0]["content"] == "Historique conservé"
    assert db.tables["oria_assistant_requests"]
    assert db.tables["oria_assistant_sales"]
    assert db.tables["oria_assistant_commercial_reports"]


def test_archive_is_idempotent(monkeypatch):
    db = sample_db(archived_at="2026-11-20T12:00:00+00:00")
    monkeypatch.setattr(service, "supabase", db)
    result = service.archive_owner_assistant("owner-1", "assistant-1")
    assert result["archived_at"] == "2026-11-20T12:00:00+00:00"
    assert result["slug"] == "assistant-test-original-slug"


def test_archive_rejects_unsettled_run(monkeypatch):
    db = sample_db(run_statuses=["reserved"])
    monkeypatch.setattr(service, "supabase", db)
    with pytest.raises(HTTPException) as error:
        service.archive_owner_assistant("owner-1", "assistant-1")
    assert error.value.status_code == 409
    assert db.tables["oria_assistants"][0]["archived_at"] is None


def test_restore_reuses_same_row_slug_and_history(monkeypatch):
    db = sample_db(archived_at="2026-11-20T12:00:00+00:00")
    monkeypatch.setattr(service, "supabase", db)
    monkeypatch.setattr(service, "_pack_wallet", lambda _owner: object())
    result = service.restore_owner_assistant("owner-1", "assistant-1")
    assert result["archived_at"] is None
    assert result["id"] == "assistant-1"
    assert result["slug"] == "assistant-test-original-slug"
    assert result["is_public"] is True
    assert db.tables["oria_assistant_conversations"][0]["id"] == "conversation-1"
    assert db.tables["oria_assistant_messages"][0]["id"] == "message-1"
    assert db.tables["oria_assistant_sales"][0]["id"] == "sale-1"
    assert db.tables["oria_assistant_commercial_reports"][0]["id"] == "report-1"


def test_restore_requires_active_eligible_pack(monkeypatch):
    db = sample_db(archived_at="2026-11-20T12:00:00+00:00")
    monkeypatch.setattr(service, "supabase", db)
    def no_pack(_owner):
        raise HTTPException(403, "Un pack ORIA actif est nécessaire.")
    monkeypatch.setattr(service, "_pack_wallet", no_pack)
    with pytest.raises(HTTPException) as error:
        service.restore_owner_assistant("owner-1", "assistant-1")
    assert error.value.status_code == 403
    assert db.tables["oria_assistants"][0]["archived_at"] is not None


def test_archived_assistant_is_not_public(monkeypatch):
    db = sample_db(archived_at="2026-11-20T12:00:00+00:00")
    monkeypatch.setattr(service, "supabase", db)
    with pytest.raises(HTTPException) as error:
        service.get_public_assistant("assistant-test-original-slug")
    assert error.value.status_code == 404


def test_restored_assistant_resolves_with_original_public_slug(monkeypatch):
    db = sample_db(archived_at=None)
    monkeypatch.setattr(service, "supabase", db)
    result = service.get_public_assistant("assistant-test-original-slug")
    assert result["id"] == "assistant-1"
    assert result["slug"] == "assistant-test-original-slug"
