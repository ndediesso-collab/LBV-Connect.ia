import hashlib
import sys
import types

import pytest
from fastapi import HTTPException

# The read-only source diagnostic intentionally omits credentials/config modules.
# Install a harmless import stub so service/route unit tests can run without secrets.
if "app.core.supabase" not in sys.modules:
    core_module = types.ModuleType("app.core")
    core_module.__path__ = []
    supabase_module = types.ModuleType("app.core.supabase")
    supabase_module.supabase = object()
    sys.modules.setdefault("app.core", core_module)
    sys.modules["app.core.supabase"] = supabase_module

from app.route import oria_assistant as assistant_routes
from app.services import oria_assistant_service as assistant_service


class _Response:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db, table):
        self.db = db
        self.table = table
        self.filters = []
        self.ordering = None
        self.maximum = None
        self.selected = None

    def select(self, fields):
        self.selected = fields
        self.db.selects.setdefault(self.table, []).append(fields)
        return self

    def eq(self, key, value):
        self.filters.append(("eq", key, value))
        return self

    def in_(self, key, values):
        self.filters.append(("in", key, set(values)))
        return self

    def order(self, key, desc=False):
        self.ordering = (key, bool(desc))
        return self

    def limit(self, maximum):
        self.maximum = maximum
        return self

    def execute(self):
        rows = list(self.db.rows.get(self.table, []))
        for kind, key, value in self.filters:
            if kind == "eq":
                rows = [row for row in rows if str(row.get(key)) == str(value)]
            else:
                rows = [row for row in rows if str(row.get(key)) in value]
        if self.ordering:
            key, desc = self.ordering
            rows.sort(key=lambda row: str(row.get(key) or ""), reverse=desc)
        if self.maximum is not None:
            rows = rows[: self.maximum]
        return _Response(rows)


class _DB:
    def __init__(self, rows):
        self.rows = rows
        self.selects = {}

    def table(self, name):
        return _Query(self, name)


def test_visitor_history_restores_settled_runs_and_returns_chronological_messages(monkeypatch):
    token = "visitor-session-token"
    conversation_id = "conversation-1"
    db = _DB({
        "oria_assistant_conversations": [{
            "id": conversation_id,
            "assistant_id": "assistant-1",
            "visitor_token_hash": hashlib.sha256(token.encode()).hexdigest(),
        }],
        "oria_assistant_runs": [{"id": "run-settled", "conversation_id": conversation_id, "status": "settled_pending_persist"}],
        "oria_assistant_messages": [
            {"id": "m2", "conversation_id": conversation_id, "role": "assistant", "content": "Deuxième", "created_at": "2026-01-02T00:00:00Z"},
            {"id": "m1", "conversation_id": conversation_id, "role": "user", "content": "Premier", "created_at": "2026-01-01T00:00:00Z"},
        ],
    })
    restored = []
    monkeypatch.setattr(assistant_service, "supabase", db)
    monkeypatch.setattr(assistant_service, "_complete_saved_run", lambda run: restored.append(run["id"]))

    messages = assistant_service.visitor_messages("assistant-1", conversation_id, token)

    assert restored == ["run-settled"]
    assert [row["id"] for row in messages] == ["m1", "m2"]
    assert db.selects["oria_assistant_messages"] == ["id,role,sender_type,content,created_at"]


def test_visitor_cannot_read_history_with_another_session_token(monkeypatch):
    db = _DB({
        "oria_assistant_conversations": [{
            "id": "conversation-1",
            "assistant_id": "assistant-1",
            "visitor_token_hash": hashlib.sha256(b"right-token").hexdigest(),
        }],
    })
    monkeypatch.setattr(assistant_service, "supabase", db)

    with pytest.raises(HTTPException) as error:
        assistant_service.visitor_messages("assistant-1", "conversation-1", "wrong-token")

    assert error.value.status_code == 403


def test_visitor_conversation_list_is_scoped_to_assistant_and_visitor_secret(monkeypatch):
    token = "visitor-secret-for-conversation-history-123456"
    other_token = "another-visitor-secret-for-history-654321"
    db = _DB({
        "oria_assistant_conversations": [
            {
                "id": "same-visitor",
                "assistant_id": "assistant-1",
                "visitor_token_hash": hashlib.sha256(token.encode()).hexdigest(),
                "created_at": "2026-12-02T10:00:00Z",
            },
            {
                "id": "other-visitor",
                "assistant_id": "assistant-1",
                "visitor_token_hash": hashlib.sha256(other_token.encode()).hexdigest(),
                "created_at": "2026-12-02T11:00:00Z",
            },
            {
                "id": "other-assistant",
                "assistant_id": "assistant-2",
                "visitor_token_hash": hashlib.sha256(token.encode()).hexdigest(),
                "created_at": "2026-12-02T12:00:00Z",
            },
        ],
    })
    monkeypatch.setattr(assistant_service, "supabase", db)

    result = assistant_service.list_visitor_conversations("assistant-1", token)

    assert [row["conversation_id"] for row in result] == ["same-visitor"]


def test_visitor_conversation_list_rejects_short_secret(monkeypatch):
    db = _DB({})
    monkeypatch.setattr(assistant_service, "supabase", db)

    with pytest.raises(HTTPException) as error:
        assistant_service.list_visitor_conversations("assistant-1", "short")

    assert error.value.status_code == 401


def test_public_assistant_endpoint_enables_ticketing_only_when_pack_is_eligible_and_event_is_linked(monkeypatch):
    assistant = {
        "id": "private-id",
        "owner_user_id": "owner-123",
        "name": "Support",
        "description": "Aide les visiteurs.",
        "welcome_message": "Bonjour.",
        "slug": "support-abc",
        "commerce_business_id": "business-123",
    }
    monkeypatch.setattr(assistant_routes, "get_public_assistant", lambda _slug: assistant)
    monkeypatch.setattr(assistant_routes, "assistant_ticketing_pack_eligible", lambda owner_id: owner_id == "owner-123")
    monkeypatch.setattr(
        assistant_routes.assistant_ticketing_service,
        "list_public_events_for_assistant",
        lambda _slug: [{"slug": "after-school-party"}],
    )

    result = assistant_routes.public_assistant_info("support-abc")

    assert result["assistant"]["ticketing_enabled"] is True
    assert result["assistant"]["ticketing_notice"]
    assert "commerce_business_id" not in result["assistant"]


def test_public_assistant_endpoint_exposes_only_the_public_allowlist(monkeypatch):
    monkeypatch.setattr(assistant_routes, "get_public_assistant", lambda _slug: {
        "id": "private-id",
        "name": "Support",
        "description": "Aide les visiteurs.",
        "welcome_message": "Bonjour.",
        "slug": "support-abc",
        "owner_user_id": "owner-secret",
        "instructions": "Consignes privées du propriétaire.",
        "business_email": "private@example.test",
        "business_name": "Entreprise Exemple",
    })

    result = assistant_routes.public_assistant_info("support-abc")

    assert set(result["assistant"]) == {"name", "description", "welcome_message", "slug", "ticketing_enabled", "catalog_enabled", "ticketing_notice", "banner_url", "visitor_push_public_key"}
    assert result["assistant"]["ticketing_enabled"] is False
    assert result["assistant"]["catalog_enabled"] is False
    assert result["assistant"]["banner_url"] is None
    assert "owner_user_id" not in result["assistant"]
    assert "instructions" not in result["assistant"]
    assert "business_email" not in result["assistant"]
