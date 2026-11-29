import sys
import types

import pytest
from fastapi import HTTPException

# Import du service sans nécessiter de credentials Supabase.
if "app.core.supabase" not in sys.modules:
    core_module = types.ModuleType("app.core")
    core_module.__path__ = []
    supabase_module = types.ModuleType("app.core.supabase")
    supabase_module.supabase = object()
    sys.modules.setdefault("app.core", core_module)
    sys.modules["app.core.supabase"] = supabase_module

from app.services import oria_assistant_requests_service as service


class Response:
    def __init__(self, data):
        self.data = data


class Query:
    def __init__(self, db, table_name):
        self.db = db
        self.table_name = table_name
        self.filters = []
        self.operation = "select"
        self.payload = {}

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

    def limit(self, _limit):
        return self

    def _matches(self, row):
        for kind, key, value in self.filters:
            if kind == "eq" and str(row.get(key)) != str(value):
                return False
            if kind == "is" and value == "null" and row.get(key) is not None:
                return False
        return True

    def execute(self):
        rows = self.db.tables.setdefault(self.table_name, [])
        matched = [row for row in rows if self._matches(row)]
        if self.operation == "update":
            for row in matched:
                row.update(self.payload)
        return Response([dict(row) for row in matched])


class FakeSupabase:
    def __init__(self, rows):
        self.tables = {
            "oria_assistant_requests": rows,
            "oria_assistants": [{"id": "assistant-1", "owner_user_id": "owner-a", "name": "AFTER SCHOOL PARTY"}],
        }

    def table(self, name):
        return Query(self, name)


def test_assigns_uppercase_code_and_keeps_owner_scope(monkeypatch):
    db = FakeSupabase([{"id": "11111111-1111-4111-8111-111111111111", "owner_user_id": "owner-a", "assistant_id": "assistant-1", "access_code": None, "access_validated_at": None}])
    monkeypatch.setattr(service, "supabase", db)
    row = service.assign_owner_request_access_code("owner-a", "11111111-1111-4111-8111-111111111111", "asp-2026-a1")
    assert row["access_code"] == "ASP-2026-A1"


def test_rejects_invalid_code_format(monkeypatch):
    monkeypatch.setattr(service, "supabase", FakeSupabase([]))
    with pytest.raises(HTTPException) as error:
        service.assign_owner_request_access_code("owner-a", "11111111-1111-4111-8111-111111111111", "ab")
    assert error.value.status_code == 422


def test_rejects_changing_code_after_entry_was_validated(monkeypatch):
    db = FakeSupabase([{"id": "11111111-1111-4111-8111-111111111111", "owner_user_id": "owner-a", "assistant_id": "assistant-1", "access_code": "ASP-0001", "access_validated_at": "2026-12-11T19:00:00+01:00"}])
    monkeypatch.setattr(service, "supabase", db)
    with pytest.raises(HTTPException) as error:
        service.assign_owner_request_access_code("owner-a", "11111111-1111-4111-8111-111111111111", "ASP-0002")
    assert error.value.status_code == 409


def test_validates_entry_once_and_blocks_second_validation(monkeypatch):
    db = FakeSupabase([{"id": "11111111-1111-4111-8111-111111111111", "owner_user_id": "owner-a", "assistant_id": "assistant-1", "access_code": "ASP-0001", "access_validated_at": None}])
    monkeypatch.setattr(service, "supabase", db)
    row = service.validate_owner_request_entry("owner-a", "11111111-1111-4111-8111-111111111111")
    assert row["access_validated_at"]
    with pytest.raises(HTTPException) as error:
        service.validate_owner_request_entry("owner-a", "11111111-1111-4111-8111-111111111111")
    assert error.value.status_code == 409


def test_cannot_validate_reservation_without_code(monkeypatch):
    db = FakeSupabase([{"id": "11111111-1111-4111-8111-111111111111", "owner_user_id": "owner-a", "assistant_id": "assistant-1", "access_code": None, "access_validated_at": None}])
    monkeypatch.setattr(service, "supabase", db)
    with pytest.raises(HTTPException) as error:
        service.validate_owner_request_entry("owner-a", "11111111-1111-4111-8111-111111111111")
    assert error.value.status_code == 409


def test_code_feature_is_restricted_to_after_school_party_assistant(monkeypatch):
    db = FakeSupabase([{"id": "11111111-1111-4111-8111-111111111111", "owner_user_id": "owner-a", "assistant_id": "assistant-1", "access_code": None, "access_validated_at": None}])
    db.tables["oria_assistants"][0]["name"] = "Drive Location"
    monkeypatch.setattr(service, "supabase", db)
    with pytest.raises(HTTPException) as error:
        service.assign_owner_request_access_code("owner-a", "11111111-1111-4111-8111-111111111111", "ASP-0001")
    assert error.value.status_code == 404
