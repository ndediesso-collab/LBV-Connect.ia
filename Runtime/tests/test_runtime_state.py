from oria_runtime.state import RuntimeState


def test_message_is_durable_and_idempotent(tmp_path):
    state = RuntimeState(tmp_path / "state.sqlite3")
    message = {
        "id": "message-001",
        "cursor": 1,
        "project_id": "11111111-1111-4111-8111-111111111111",
        "payload": {"operation": "runtime.health"},
    }
    assert state.enqueue_message(message) is True
    assert state.enqueue_message(message) is False
    task = state.next_task()
    assert task["message_id"] == "message-001"
    assert state.task_status("message-001") == "running"
    state.finish_task("message-001", status="completed", result={"ok": True})
    assert state.task_status("message-001") == "completed"


def test_interrupted_task_is_not_silently_requeued(tmp_path):
    path = tmp_path / "state.sqlite3"
    state = RuntimeState(path)
    state.enqueue_message({
        "id": "message-002", "cursor": 2,
        "project_id": "11111111-1111-4111-8111-111111111111", "payload": {"operation": "runtime.health"},
    })
    state.next_task()
    recovered = RuntimeState(path)
    assert recovered.task_status("message-002") == "interrupted"
    assert recovered.next_task() is None


def test_project_is_not_ready_for_autosync_while_another_task_is_active(tmp_path):
    state = RuntimeState(tmp_path / "state.sqlite3")
    project = "11111111-1111-4111-8111-111111111111"
    first = {"id": "message-003", "cursor": 3, "project_id": project, "payload": {"operation": "runtime.health"}}
    second = {"id": "message-004", "cursor": 4, "project_id": project, "payload": {"operation": "runtime.health"}}
    state.enqueue_message(first)
    task1 = state.next_task()
    state.finish_task(task1["message_id"], status="completed", result={"ok": True})
    assert state.tracked_projects() == [project]
    state.enqueue_message(second)
    assert state.tracked_projects() == []
    task2 = state.next_task()
    state.finish_task(task2["message_id"], status="failed", result={"ok": False})
    assert state.tracked_projects() == [project]
