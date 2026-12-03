from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.oria_collab_group_ai_service import _ensure_group_available


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows

    def eq(self, *_args):
        return self

    def limit(self, *_args):
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class FakeTable:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_args):
        return FakeQuery(self.rows)


class FakeDb:
    def __init__(self, rows):
        self.rows = rows

    def table(self, _name):
        return FakeTable(self.rows)


def test_active_group_allows_ai_request():
    _ensure_group_available(FakeDb([{"id": "group", "archived": False}]), "space", "group")


def test_archived_or_deleted_group_blocks_ai_request():
    with pytest.raises(HTTPException) as error:
        _ensure_group_available(FakeDb([{"id": "group", "archived": True}]), "space", "group")
    assert error.value.status_code == 409


def test_group_from_another_space_is_not_found():
    with pytest.raises(HTTPException) as error:
        _ensure_group_available(FakeDb([]), "space", "foreign-group")
    assert error.value.status_code == 404
