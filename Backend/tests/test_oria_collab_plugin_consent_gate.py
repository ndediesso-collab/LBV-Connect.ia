from __future__ import annotations

import asyncio
import os

os.environ.setdefault("NEXT_PUBLIC_SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("OPENAI_KEY", "sk-test-only")
os.environ.setdefault(
    "SUPABASE_SERVICE_ROLE_KEY",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiIjoic2VydmljZV9yb2xlIiwicm9sZSI6InNlcnZpY2Vfcm9sZSJ9.signature",
)

import pytest
from fastapi import HTTPException

from app.services import oria_collab_group_ai_service as group_ai
from app.services import oria_collab_provider_adapter as provider_adapter


class _Groups:
    def _context(self, _actor_id):
        return {"pack_id": "pro"}


def test_collaborative_plugin_request_without_share_consent_stops_before_reservation(monkeypatch):
    service = group_ai.GroupAiService.__new__(group_ai.GroupAiService)
    service.groups = _Groups()
    service.db = object()

    monkeypatch.setattr(group_ai, "require_group_ai", lambda **_kwargs: None)
    monkeypatch.setattr(group_ai, "plugin_tools_requested", lambda _message: True)
    monkeypatch.setattr(provider_adapter, "selection_for_collab_pack", lambda *_args: object())

    calls = {"reservation": 0}
    def fake_rpc(*_args, **_kwargs):
        calls["reservation"] += 1
        return {}

    monkeypatch.setattr(group_ai, "_safe_rpc", fake_rpc)

    with pytest.raises(HTTPException) as caught:
        asyncio.run(service.ask(
            "member-1",
            group_id="group-1",
            request_id="request-1",
            model="claude-haiku-5.5",
            prompt="@ORIA consulte mes mails Gmail",
            reasoning_mode="balanced",
            share_personal_data=False,
        ))

    assert caught.value.status_code == 409
    assert "visibles par tous les membres" in str(caught.value.detail)
    assert "Coche la confirmation" in str(caught.value.detail)
    assert calls["reservation"] == 0


def test_group_history_marks_each_message_with_verified_sender_label():
    from app.services.oria_collab_memory_v2 import _history_entry

    entry = _history_entry(
        {"sender_kind": "member", "sender_user_id": "member-b",
         "created_at": "2026-12-04T12:00:00Z", "content": "Bonjour"},
        {"member-b": "Nadia N. (membre)"},
    )
    assert entry is not None
    assert entry["role"] == "user"
    assert "[Message de Nadia N. (membre)" in entry["content"]

    unknown = _history_entry(
        {"sender_kind": "member", "sender_user_id": "unknown", "content": "Bonjour"},
        {"member-b": "Nadia N. (membre)"},
    )
    assert unknown is not None
    assert "membre non identifié" in unknown["content"]
