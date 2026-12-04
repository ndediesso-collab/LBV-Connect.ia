"""Offline tests for secure ORIA Collaboratif message/group deletion flows."""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.oria_collab_chat_hub_service import ChatHubService


WORKSPACE = str(uuid4())
GROUP = str(uuid4())
MESSAGE = str(uuid4())
FILE = str(uuid4())
ACTOR = str(uuid4())


class Query:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class FakeDB:
    def __init__(self, general_rows=None):
        self.general_rows = general_rows or []

    def table(self, _name):
        return Query(self.general_rows)


class FakeHub(ChatHubService):
    def __init__(self, db=None, files=None, general_rows=None):
        super().__init__(db or FakeDB(general_rows))
        self.file_rows = files or []
        self.rpc_calls = []
        self.removed_paths = []

    def files(self, _actor, _space, _kind, _room):
        return {"success": True, "workspace_id": WORKSPACE,
                "room_id": GROUP, "files": self.file_rows}

    def _files_for_messages(self, _actor, _space, _group, message_ids):
        return [row for row in self.file_rows if row.get("message_id") in message_ids]

    def _files_for_group(self, _actor, _space, _group):
        return self.file_rows

    def group_read(self, *_args, **_kwargs):
        return {"success": True, "workspace_id": WORKSPACE, "messages": []}

    def _rpc(self, name, _actor, _space, **params):
        self.rpc_calls.append((name, params))
        if name == "oria_collab_chat_file_access_v1":
            return {"success": True, "workspace_id": WORKSPACE,
                    "file_id": params["p_file_id"],
                    "storage_path": f"{WORKSPACE}/{params['p_file_id']}/file.png"}
        if name == "oria_collab_chat_group_messages_delete_v1":
            return {"success": True, "workspace_id": WORKSPACE,
                    "group_id": GROUP, "deleted_count": len(params["p_message_ids"])}
        if name == "oria_collab_chat_group_delete_v1":
            return {"success": True, "workspace_id": WORKSPACE,
                    "group_id": GROUP}
        raise AssertionError(f"Unexpected RPC: {name}")

    def _remove_storage_paths(self, paths):
        self.removed_paths.extend(paths)
        return True


def test_delete_message_calls_authoritative_rpc_and_removes_private_object():
    hub = FakeHub(files=[{
        "id": FILE,
        "message_id": MESSAGE,
        "original_name": "photo.png",
        "mime_type": "image/png",
        "size_bytes": 128,
    }])

    result = hub.delete_human_messages(ACTOR, WORKSPACE, GROUP, [MESSAGE])

    assert result["success"] is True
    assert result["deleted_count"] == 1
    assert result["storage_cleanup_pending"] is False
    assert [call[0] for call in hub.rpc_calls] == [
        "oria_collab_chat_file_access_v1",
        "oria_collab_chat_group_messages_delete_v1",
    ]
    assert hub.removed_paths == [f"{WORKSPACE}/{FILE}/file.png"]


def test_delete_message_rejects_duplicate_ids_before_database_call():
    hub = FakeHub()

    with pytest.raises(HTTPException) as error:
        hub.delete_human_messages(ACTOR, WORKSPACE, GROUP, [MESSAGE, MESSAGE])

    assert error.value.status_code == 422
    assert hub.rpc_calls == []


def test_delete_group_refuses_the_general_room():
    hub = FakeHub(general_rows=[{"group_id": GROUP}])

    with pytest.raises(HTTPException) as error:
        hub.delete_group(ACTOR, WORKSPACE, GROUP)

    assert error.value.status_code == 409
    assert hub.rpc_calls == []


def test_delete_group_marks_group_and_cleans_its_private_files():
    hub = FakeHub(
        files=[{
            "id": FILE,
            "message_id": MESSAGE,
            "original_name": "photo.png",
            "mime_type": "image/png",
            "size_bytes": 128,
        }],
        general_rows=[],
    )

    result = hub.delete_group(ACTOR, WORKSPACE, GROUP)

    assert result["success"] is True
    assert result["storage_cleanup_pending"] is False
    assert [call[0] for call in hub.rpc_calls] == [
        "oria_collab_chat_file_access_v1",
        "oria_collab_chat_group_delete_v1",
    ]
    assert hub.removed_paths == [f"{WORKSPACE}/{FILE}/file.png"]


def test_delete_group_keeps_database_tombstone_when_storage_cleanup_fails():
    class FailedCleanupHub(FakeHub):
        def _remove_storage_paths(self, paths):
            self.removed_paths.extend(paths)
            return False

    hub = FailedCleanupHub(files=[{
        "id": FILE,
        "message_id": MESSAGE,
        "original_name": "photo.png",
        "mime_type": "image/png",
        "size_bytes": 128,
    }])

    result = hub.delete_group(ACTOR, WORKSPACE, GROUP)

    assert result["success"] is True
    assert result["storage_cleanup_pending"] is True
    assert result["storage_cleanup_pending_count"] == 1
