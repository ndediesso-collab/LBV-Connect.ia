from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.oria_collab_chat_hub_service import ChatHubService, valid_file_name


class FakeQuery:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return SimpleNamespace(data=self.data)


class FakeDb:
    def __init__(self):
        self.calls = []

    def rpc(self, name, params):
        self.calls.append((name, params))
        if name == "oria_collab_chat_group_delete_v1":
            data = {"success": True, "workspace_id": params["p_workspace_id"], "group_id": params["p_group_id"]}
        else:
            data = {"success": True, "workspace_id": params["p_workspace_id"], "group_id": params["p_group_id"], "deleted_count": len(params["p_message_ids"])}
        return FakeQuery(data)


def enable(monkeypatch):
    monkeypatch.setenv("ORIA_COLLABORATIF_ENABLED", "1")
    monkeypatch.setenv("ORIA_COLLAB_WORKSPACE_CONTEXT_ENABLED", "1")
    monkeypatch.setenv("ORIA_COLLAB_CHAT_UNIFIED_ENABLED", "1")


def test_delete_group_uses_workspace_scoped_rpc(monkeypatch):
    enable(monkeypatch)
    db = FakeDb()
    workspace_id, group_id, actor_id = str(uuid4()), str(uuid4()), str(uuid4())
    result = ChatHubService(db).delete_group(actor_id, workspace_id, group_id)
    assert result["success"] is True
    name, params = db.calls[0]
    assert name == "oria_collab_chat_group_delete_v1"
    assert params["p_workspace_id"] == workspace_id
    assert params["p_group_id"] == group_id
    assert params["p_actor_user_id"] == actor_id


def test_delete_messages_passes_unique_message_ids_in_one_rpc(monkeypatch):
    enable(monkeypatch)
    db = FakeDb()
    workspace_id, group_id, actor_id = str(uuid4()), str(uuid4()), str(uuid4())
    ids = [str(uuid4()), str(uuid4())]
    result = ChatHubService(db).delete_messages(actor_id, workspace_id, group_id, ids)
    assert result["success"] is True
    assert result["deleted_count"] == 2
    name, params = db.calls[0]
    assert name == "oria_collab_chat_group_messages_delete_v1"
    assert params["p_message_ids"] == ids


def test_delete_messages_rejects_invalid_selection_without_rpc():
    db = FakeDb()
    service = ChatHubService(db)
    workspace_id, group_id, actor_id = str(uuid4()), str(uuid4()), str(uuid4())
    with pytest.raises(HTTPException) as empty:
        service.delete_messages(actor_id, workspace_id, group_id, [])
    assert empty.value.status_code == 422
    with pytest.raises(HTTPException) as too_many:
        service.delete_messages(actor_id, workspace_id, group_id, [str(uuid4()) for _ in range(51)])
    assert too_many.value.status_code == 422
    repeated = str(uuid4())
    with pytest.raises(HTTPException) as duplicate:
        service.delete_messages(actor_id, workspace_id, group_id, [repeated, repeated])
    assert duplicate.value.status_code == 422
    assert db.calls == []


def test_group_media_whitelist_includes_short_video_files():
    assert valid_file_name("event.mp4") == ("event.mp4", "video/mp4")
    assert valid_file_name("recap.mov") == ("recap.mov", "video/quicktime")
    with pytest.raises(HTTPException) as invalid:
        valid_file_name("script.svg")
    assert invalid.value.status_code == 415
