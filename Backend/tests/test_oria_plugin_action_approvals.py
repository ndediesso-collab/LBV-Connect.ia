import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.services import oria_plugin_actions_service as actions


def test_action_payload_requires_known_provider_action_pair_and_visible_preview():
    payload = actions._validate_action_payload(
        provider="google",
        action_name="gmail.send_email",
        arguments={"to": "client@example.com", "subject": "Invoice"},
        preview={"title": "Envoyer un e-mail", "recipient": "client@example.com"},
        ttl_seconds=300,
    )
    assert payload["arguments"]["to"] == "client@example.com"

    mcp_payload = actions._validate_action_payload(
        provider="mcp",
        action_name="mcp.execute_tool",
        arguments={
            "connection_id": "00000000-0000-0000-0000-000000000020",
            "tool_name": "create_file",
            "arguments": {"path": "docs/readme.md"},
        },
        preview={"title": "Créer un fichier", "connection": "Mon serveur"},
        ttl_seconds=300,
    )
    assert mcp_payload["preview"]["connection"] == "Mon serveur"

    with pytest.raises(ValueError, match="non autorisé"):
        actions._validate_action_payload(
            provider="github", action_name="gmail.send_email",
            arguments={}, preview={"title": "x"}, ttl_seconds=300,
        )

    with pytest.raises(ValueError, match="aperçu visible"):
        actions._validate_action_payload(
            provider="google", action_name="gmail.send_email",
            arguments={}, preview={}, ttl_seconds=300,
        )


@pytest.mark.parametrize("ttl", [0, 29, 601, True, 1.5])
def test_action_payload_rejects_invalid_expiration(ttl):
    with pytest.raises(ValueError, match="durée de confirmation"):
        actions._validate_action_payload(
            provider="google", action_name="gmail.send_email",
            arguments={}, preview={"title": "Envoyer"}, ttl_seconds=ttl,
        )


def test_action_payload_has_a_hard_serialized_size_limit():
    with pytest.raises(ValueError, match="dépasse la limite"):
        actions._validate_action_payload(
            provider="google",
            action_name="gmail.send_email",
            arguments={"body": "x" * actions.MAX_ACTION_PAYLOAD_BYTES},
            preview={"title": "Envoyer"},
            ttl_seconds=300,
        )


class _FakeQuery:
    def __init__(self, db, table):
        self.db = db
        self.table_name = table
        self.operation = None
        self.payload = None
        self.filters = []

    def insert(self, payload):
        self.operation, self.payload = "insert", payload
        return self

    def update(self, payload):
        self.operation, self.payload = "update", payload
        return self

    def select(self, columns):
        if self.operation is None:
            self.operation = "select"
        self.columns = columns
        return self

    def eq(self, key, value):
        self.filters.append(("eq", key, value))
        return self

    def in_(self, key, values):
        self.filters.append(("in", key, values))
        return self

    def gt(self, key, value):
        self.filters.append(("gt", key, value))
        return self

    def order(self, key, desc=False):
        self.filters.append(("order", key, desc))
        return self

    def limit(self, value):
        self.filters.append(("limit", value))
        return self

    def execute(self):
        self.db.last_query = self
        if self.operation == "insert":
            self.db.inserted.append(self.payload)
            return SimpleNamespace(data=[self.payload])
        if self.operation == "update":
            return SimpleNamespace(data=[{"id": "00000000-0000-0000-0000-000000000001"}])
        return SimpleNamespace(data=self.db.selected_rows)


class _FakeRpc:
    def __init__(self, db, name, params):
        self.db, self.name, self.params = db, name, params

    def execute(self):
        self.db.last_rpc = (self.name, self.params)
        return SimpleNamespace(data=self.db.rpc_rows)


class _FakeSupabase:
    def __init__(self):
        self.inserted = []
        self.selected_rows = []
        self.rpc_rows = []
        self.last_query = None
        self.last_rpc = None

    def table(self, name):
        self.table_name = name
        return _FakeQuery(self, name)

    def rpc(self, name, params):
        return _FakeRpc(self, name, params)


def _fake_crypto(monkeypatch):
    monkeypatch.setattr(
        actions.credentials, "_encrypt_json",
        lambda payload, *, aad: json.dumps({"payload": payload, "aad": aad}),
    )
    monkeypatch.setattr(
        actions.credentials, "_decrypt_json",
        lambda value, *, aad: json.loads(value)["payload"],
    )


def test_create_pending_action_encrypts_payload_and_does_not_execute_it(monkeypatch):
    db = _FakeSupabase()
    monkeypatch.setattr(actions, "supabase", db)
    _fake_crypto(monkeypatch)

    action = actions.create_pending_action(
        user_id="00000000-0000-0000-0000-000000000010",
        provider="google",
        action_name="gmail.send_email",
        arguments={"to": "client@example.com", "body": "Hello"},
        preview={"title": "Envoyer un e-mail", "recipient": "client@example.com"},
    )

    row = db.inserted[0]
    assert UUID(row["id"])
    assert row["status"] == "pending"
    assert row["payload_ciphertext"].startswith('{"payload":')
    assert action["status"] == "pending"
    assert action["preview"]["title"] == "Envoyer un e-mail"
    assert "arguments" not in action
    assert db.last_query.table_name == "oria_plugin_pending_actions"


def test_execute_claimed_mcp_action_calls_approved_tool_after_confirmation(monkeypatch):
    from app.services import oria_mcp_service

    calls = []
    settled = {}
    user_id = "00000000-0000-0000-0000-000000000010"
    action_id = "00000000-0000-0000-0000-000000000001"
    expected = {"success": True, "tool": "create_file", "result": {"path": "docs/readme.md"}}

    monkeypatch.setattr(
        oria_mcp_service,
        "execute_tool_sync",
        lambda **kwargs: calls.append(kwargs) or expected,
    )
    monkeypatch.setattr(
        actions,
        "finish_claimed_action",
        lambda **kwargs: settled.update(kwargs),
    )

    result = actions.execute_claimed_action(
        action={
            "id": action_id,
            "provider": "mcp",
            "action_name": "mcp.execute_tool",
            "status": "executing",
            "_arguments": {
                "connection_id": "00000000-0000-0000-0000-000000000020",
                "tool_name": "create_file",
                "arguments": {"path": "docs/readme.md"},
            },
        },
        user_id=user_id,
    )

    assert result == expected
    assert calls == [{
        "user_id": user_id,
        "connection_id": "00000000-0000-0000-0000-000000000020",
        "tool_name": "create_file",
        "arguments": {"path": "docs/readme.md"},
    }]
    assert settled["succeeded"] is True
    assert settled["uncertain"] is False
    assert settled["result_summary"]["tool_name"] == "create_file"


def test_confirm_and_claim_are_separate_atomic_server_transitions(monkeypatch):
    db = _FakeSupabase()
    monkeypatch.setattr(actions, "supabase", db)
    _fake_crypto(monkeypatch)
    user_id = "00000000-0000-0000-0000-000000000010"
    action_id = "00000000-0000-0000-0000-000000000001"
    row = {
        "id": action_id,
        "user_id": user_id,
        "provider": "google",
        "action_name": "gmail.send_email",
        "status": "approved",
        "payload_ciphertext": json.dumps({
            "payload": {
                "arguments": {"to": "client@example.com"},
                "preview": {"title": "Envoyer", "recipient": "client@example.com"},
            }
        }),
    }
    db.rpc_rows = [row]

    approved = actions.confirm_pending_action(action_id=action_id, user_id=user_id)
    assert db.last_rpc == (
        "oria_plugin_approve_pending_action",
        {"p_action_id": action_id, "p_user_id": user_id},
    )
    assert approved["status"] == "approved"
    assert approved["preview"]["recipient"] == "client@example.com"

    row["status"] = "executing"
    claimed = actions.claim_approved_action(action_id=action_id, user_id=user_id)
    assert db.last_rpc == (
        "oria_plugin_claim_pending_action",
        {"p_action_id": action_id, "p_user_id": user_id},
    )
    assert claimed["status"] == "executing"
    assert claimed["_arguments"]["to"] == "client@example.com"


def test_missing_rpc_result_means_expired_or_already_consumed(monkeypatch):
    db = _FakeSupabase()
    monkeypatch.setattr(actions, "supabase", db)
    db.rpc_rows = []

    with pytest.raises(actions.PluginActionNotAvailable, match="expiré"):
        actions.confirm_pending_action(
            action_id="00000000-0000-0000-0000-000000000001",
            user_id="00000000-0000-0000-0000-000000000010",
        )


def test_cancel_is_bound_to_owner_and_only_pending_or_approved(monkeypatch):
    db = _FakeSupabase()
    monkeypatch.setattr(actions, "supabase", db)

    actions.cancel_pending_action(
        action_id="00000000-0000-0000-0000-000000000001",
        user_id="00000000-0000-0000-0000-000000000010",
    )
    query = db.last_query
    assert query.payload["status"] == "cancelled"
    assert ("eq", "user_id", "00000000-0000-0000-0000-000000000010") in query.filters
    assert ("in", "status", ["pending", "approved"]) in query.filters


def test_finish_requires_a_claimed_action_and_small_summary(monkeypatch):
    db = _FakeSupabase()
    monkeypatch.setattr(actions, "supabase", db)
    action_id = "00000000-0000-0000-0000-000000000001"
    user_id = "00000000-0000-0000-0000-000000000010"

    actions.finish_claimed_action(
        action_id=action_id, user_id=user_id, succeeded=True,
        result_summary={"provider_id": "message-123"},
    )
    query = db.last_query
    assert query.payload["status"] == "succeeded"
    assert ("eq", "status", "executing") in query.filters
    assert ("eq", "user_id", user_id) in query.filters

    with pytest.raises(ValueError, match="trop volumineux"):
        actions.finish_claimed_action(
            action_id=action_id, user_id=user_id, succeeded=True,
            result_summary={"result": "x" * 2_100},
        )



def test_confirm_and_claim_uses_one_atomic_transition(monkeypatch):
    db = _FakeSupabase()
    monkeypatch.setattr(actions, "supabase", db)
    _fake_crypto(monkeypatch)
    user_id = "00000000-0000-0000-0000-000000000010"
    action_id = "00000000-0000-0000-0000-000000000001"
    db.rpc_rows = [{
        "id": action_id,
        "user_id": user_id,
        "provider": "google",
        "action_name": "gmail.send_email",
        "status": "executing",
        "payload_ciphertext": json.dumps({
            "payload": {
                "arguments": {"to": ["test@example.com"], "cc": [], "bcc": [], "subject": "Test", "body": "Hello"},
                "preview": {"title": "Envoyer un e-mail"},
            }
        }),
    }]

    claimed = actions.confirm_and_claim_pending_action(action_id=action_id, user_id=user_id)

    assert db.last_rpc == (
        "oria_plugin_confirm_and_claim_action",
        {"p_action_id": action_id, "p_user_id": user_id},
    )
    assert claimed["status"] == "executing"
    assert claimed["_arguments"]["to"] == ["test@example.com"]


def test_prepare_gmail_send_action_persists_encrypted_preview_without_sending(monkeypatch):
    db = _FakeSupabase()
    monkeypatch.setattr(actions, "supabase", db)
    _fake_crypto(monkeypatch)

    proposal = actions.prepare_gmail_send_action(
        user_id="00000000-0000-0000-0000-000000000010",
        arguments={
            "to": "Client Example <client@example.com>",
            "cc": "copy@example.com",
            "bcc": None,
            "subject": "Facture de décembre",
            "body": "Bonjour,\nVoici votre facture.",
        },
    )

    assert proposal["status"] == "pending"
    assert "client@example.com" in proposal["preview"]["to"]
    assert proposal["preview"]["subject"] == "Facture de décembre"
    assert db.inserted[0]["status"] == "pending"
    assert "body" not in db.inserted[0]


def test_prepare_gmail_send_action_rejects_header_injection_and_empty_recipients():
    with pytest.raises(ValueError, match="invalide"):
        actions.prepare_gmail_send_action(
            user_id="00000000-0000-0000-0000-000000000010",
            arguments={
                "to": "client@example.com\r\nBcc: attacker@example.com",
                "cc": None, "bcc": None, "subject": "Test", "body": "Hello",
            },
        )
    with pytest.raises(ValueError, match="destinataire"):
        actions.prepare_gmail_send_action(
            user_id="00000000-0000-0000-0000-000000000010",
            arguments={
                "to": "", "cc": None, "bcc": None, "subject": "Test", "body": "Hello",
            },
        )


def test_finish_claimed_action_can_mark_provider_outcome_uncertain(monkeypatch):
    db = _FakeSupabase()
    monkeypatch.setattr(actions, "supabase", db)
    actions.finish_claimed_action(
        action_id="00000000-0000-0000-0000-000000000001",
        user_id="00000000-0000-0000-0000-000000000010",
        succeeded=False,
        uncertain=True,
        result_summary={"error_code": "provider_outcome_uncertain"},
    )
    assert db.last_query.payload["status"] == "uncertain"



def test_execute_claimed_gmail_action_sends_only_after_claim_and_records_success(monkeypatch):
    import base64
    from email import message_from_bytes
    from email.header import decode_header, make_header

    user_id = "00000000-0000-0000-0000-000000000010"
    action_id = "00000000-0000-0000-0000-000000000001"
    monkeypatch.setattr(actions.credentials, "_connection_row", lambda *_: {
        "user_id": user_id, "provider": "google", "status": "connected",
        "scopes": [actions.GMAIL_SEND_SCOPE],
    })
    monkeypatch.setattr(actions.credentials, "_decode_connection", lambda _row: {
        "access_token": "gmail-test-token",
    })
    monkeypatch.setattr(actions.credentials, "_refresh_if_needed", lambda _row, value: value)
    monkeypatch.setattr(actions, "_send_action_audit_start", lambda _uid: "audit-1")
    finished_audit = {}
    monkeypatch.setattr(
        actions, "_send_action_audit_finish",
        lambda audit_id, **kwargs: finished_audit.update({"id": audit_id, **kwargs}),
    )
    settled = {}
    monkeypatch.setattr(
        actions, "finish_claimed_action",
        lambda **kwargs: settled.update(kwargs),
    )

    captured = {}
    class FakeResponse:
        status_code = 200
        def json(self):
            return {"id": "gmail-message-123", "threadId": "gmail-thread-456"}

    class FakeClient:
        def __init__(self, **kwargs):
            captured["client_options"] = kwargs
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def post(self, url, **kwargs):
            captured.update({"url": url, **kwargs})
            return FakeResponse()

    monkeypatch.setattr(actions.httpx, "Client", FakeClient)
    result = actions.execute_claimed_action(
        action={
            "id": action_id,
            "provider": "google",
            "action_name": "gmail.send_email",
            "status": "executing",
            "_arguments": {
                "to": ["Client Example <client@example.com>"],
                "cc": ["copy@example.com"],
                "bcc": ["hidden@example.com"],
                "subject": "Facture de décembre",
                "body": "Bonjour, voici votre facture.",
            },
        },
        user_id=user_id,
    )

    assert captured["url"] == actions.GMAIL_SEND_URL
    assert captured["headers"]["Authorization"] == "Bearer gmail-test-token"
    message = message_from_bytes(base64.urlsafe_b64decode(captured["json"]["raw"] + "==="))
    assert message["To"] == "Client Example <client@example.com>"
    assert message["Cc"] == "copy@example.com"
    assert message["Bcc"] == "hidden@example.com"
    assert str(make_header(decode_header(message["Subject"]))) == "Facture de décembre"
    assert result["provider_message_id"] == "gmail-message-123"
    assert settled["succeeded"] is True
    assert settled["uncertain"] is False
    assert finished_audit["status"] == "success"


def test_execute_claimed_gmail_action_marks_uncertain_timeout_and_never_retries(monkeypatch):
    import httpx

    user_id = "00000000-0000-0000-0000-000000000010"
    attempts = {"count": 0}
    settled = {}
    monkeypatch.setattr(actions.credentials, "_connection_row", lambda *_: {
        "user_id": user_id, "provider": "google", "status": "connected",
        "scopes": [actions.GMAIL_SEND_SCOPE],
    })
    monkeypatch.setattr(actions.credentials, "_decode_connection", lambda _row: {
        "access_token": "gmail-test-token",
    })
    monkeypatch.setattr(actions.credentials, "_refresh_if_needed", lambda _row, value: value)
    monkeypatch.setattr(actions, "_send_action_audit_start", lambda _uid: "audit-2")
    monkeypatch.setattr(actions, "_send_action_audit_finish", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        actions, "finish_claimed_action",
        lambda **kwargs: settled.update(kwargs),
    )

    class TimeoutClient:
        def __init__(self, **_kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return False
        def post(self, *_args, **_kwargs):
            attempts["count"] += 1
            raise httpx.ConnectTimeout("provider result unknown")

    monkeypatch.setattr(actions.httpx, "Client", TimeoutClient)
    with pytest.raises(actions.PluginActionExecutionUncertain, match="Vérifie ta boîte d'envoi"):
        actions.execute_claimed_action(
            action={
                "id": "00000000-0000-0000-0000-000000000001",
                "provider": "google",
                "action_name": "gmail.send_email",
                "status": "executing",
                "_arguments": {
                    "to": ["client@example.com"], "cc": [], "bcc": [],
                    "subject": "Test", "body": "Hello",
                },
            },
            user_id=user_id,
        )
    assert attempts["count"] == 1
    assert settled["succeeded"] is False
    assert settled["uncertain"] is True



def test_decode_action_rejects_provider_action_mismatch(monkeypatch):
    _fake_crypto(monkeypatch)
    row = {
        "id": "00000000-0000-0000-0000-000000000001",
        "user_id": "00000000-0000-0000-0000-000000000010",
        "provider": "github",
        "action_name": "gmail.send_email",
        "status": "pending",
        "payload_ciphertext": json.dumps({
            "payload": {
                "arguments": {"to": ["client@example.com"]},
                "preview": {"title": "Envoyer"},
            }
        }),
    }
    with pytest.raises(actions.PluginActionNotAvailable, match="ne correspondent pas"):
        actions._decode_action(
            row, user_id="00000000-0000-0000-0000-000000000010"
        )
