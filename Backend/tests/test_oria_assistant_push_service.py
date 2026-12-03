from datetime import datetime
import sys
import types

from app.services import oria_assistant_push_service
from app.services.oria_assistant_push_service import build_credit_threshold_events


def test_credit_threshold_crossing_emits_each_crossed_level():
    now = datetime.fromisoformat("2026-11-26T10:00:00+01:00")
    events = build_credit_threshold_events("owner-1", 6200, 800, now=now)
    assert [event["tag"] for event in events] == [
        "oria-assistant-credits-5000",
        "oria-assistant-credits-3000",
        "oria-assistant-credits-1000",
    ]
    assert all(event["url"] == "/packs" for event in events)
    assert all("6200" not in event["body"] for event in events)
    assert all(event["dedupe_key"].endswith("2026-11-26") for event in events)


def test_zero_balance_emits_zero_alert():
    events = build_credit_threshold_events(
        "owner-1", 1200, 0,
        now=datetime.fromisoformat("2026-11-26T10:00:00+01:00"),
    )
    assert [event["tag"] for event in events] == [
        "oria-assistant-credits-1000", "oria-assistant-credits-0"
    ]
    assert events[-1]["title"] == "Crédits ORIA épuisés"
    assert events[-1]["url"] == "/packs"


def test_no_event_without_threshold_crossing_or_when_balance_increases():
    now = datetime.fromisoformat("2026-11-26T10:00:00+01:00")
    assert build_credit_threshold_events("owner-1", 4500, 4000, now=now) == []
    assert build_credit_threshold_events("owner-1", 1000, 900, now=now) == []
    assert build_credit_threshold_events("owner-1", 900, 5000, now=now) == []



class _Response:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db, table):
        self.db, self.table = db, table
        self.filters = []
        self.deleted = False

    def select(self, _fields):
        return self

    def eq(self, key, value):
        self.filters.append((key, value))
        return self

    def limit(self, _limit):
        return self

    def delete(self):
        self.deleted = True
        return self

    def execute(self):
        if self.deleted:
            self.db.deleted.append((self.table, self.filters))
            return _Response([])
        rows = self.db.tables.get(self.table, [])
        for key, value in self.filters:
            rows = [row for row in rows if str(row.get(key)) == str(value)]
        return _Response(rows)


class _Db:
    def __init__(self, events):
        self.events = events
        self.tables = {
            "oria_assistant_push_preferences": [{"owner_user_id": "owner-1", "push_enabled": True}],
            "oria_collab_push_devices_p16": [{
                "id": "owner-device", "endpoint": "https://push.example.test/owner",
                "p256dh": "p" * 48, "auth_key": "a" * 16,
            }],
            "oria_assistant_visitor_push_subscriptions": [{
                "id": "visitor-device", "assistant_id": "assistant-1",
                "conversation_id": "conversation-1", "visitor_token_sha256": "a" * 64,
                "endpoint": "https://push.example.test/visitor",
                "p256dh": "p" * 48, "auth_key": "a" * 16,
            }],
        }
        self.finished = []
        self.deleted = []

    def rpc(self, name, payload):
        if name == "oria_assistant_customer_notifications_claim_v1":
            return _Response({"success": True, "events": self.events})
        if name == "oria_assistant_customer_notifications_finish_v1":
            self.finished.append(payload)
            return _Response({"success": True})
        raise AssertionError(name)

    def table(self, name):
        return _Query(self, name)


def test_c6_dispatch_delivers_owner_and_visitor_notifications(monkeypatch):
    events = [
        {
            "id": "event-owner", "recipient_type": "owner", "owner_user_id": "owner-1",
            "assistant_id": "assistant-1", "conversation_id": "conversation-1",
            "title": "Nouveau message client", "body": "Un client attend votre réponse.",
            "url": "/assistant/inbox", "tag": "owner-message", "attempt_count": 1,
            "lease_token": "lease-owner",
        },
        {
            "id": "event-visitor", "recipient_type": "visitor", "owner_user_id": None,
            "assistant_id": "assistant-1", "conversation_id": "conversation-1",
            "visitor_token_sha256": "a" * 64,
            "title": "Nouveau message de l'entreprise", "body": "L'entreprise vous a répondu.",
            "url": "/a/assistant-c6", "tag": "visitor-message", "attempt_count": 1,
            "lease_token": "lease-visitor",
        },
    ]
    db = _Db(events)
    delivered = []
    module = types.ModuleType("pywebpush")
    module.webpush = lambda **kwargs: delivered.append(kwargs)
    class WebPushException(Exception):
        pass
    module.WebPushException = WebPushException
    monkeypatch.setitem(sys.modules, "pywebpush", module)
    monkeypatch.setattr(oria_assistant_push_service, "worker_ready", lambda: True)
    monkeypatch.setenv("ORIA_COLLAB_VAPID_PRIVATE_KEY", "private")
    monkeypatch.setenv("ORIA_COLLAB_VAPID_SUBJECT", "mailto:push@example.test")

    result = oria_assistant_push_service.dispatch_customer_notifications_batch(db)

    assert result["claimed"] == 2
    assert result["sent"] == 2
    assert len(delivered) == 2
    assert len(db.finished) == 2
    assert {item["p_outcome"] for item in db.finished} == {"sent"}


def test_c6_dispatch_skips_visitors_without_push_subscription(monkeypatch):
    event = {
        "id": "event-visitor", "recipient_type": "visitor", "owner_user_id": None,
        "assistant_id": "assistant-1", "conversation_id": "conversation-1",
        "visitor_token_sha256": "b" * 64,
        "title": "Document prêt", "body": "Un document est disponible.",
        "url": "/a/assistant-c6", "tag": "doc", "attempt_count": 1,
        "lease_token": "lease-visitor",
    }
    db = _Db([event])
    db.tables["oria_assistant_visitor_push_subscriptions"] = []
    module = types.ModuleType("pywebpush")
    module.webpush = lambda **kwargs: None
    module.WebPushException = type("WebPushException", (Exception,), {})
    monkeypatch.setitem(sys.modules, "pywebpush", module)
    monkeypatch.setattr(oria_assistant_push_service, "worker_ready", lambda: True)
    monkeypatch.setenv("ORIA_COLLAB_VAPID_PRIVATE_KEY", "private")
    monkeypatch.setenv("ORIA_COLLAB_VAPID_SUBJECT", "mailto:push@example.test")

    result = oria_assistant_push_service.dispatch_customer_notifications_batch(db)

    assert result["skipped"] == 1
    assert db.finished[0]["p_outcome"] == "skipped"
