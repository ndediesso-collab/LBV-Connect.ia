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
        "project_id": "11111111-1111-4111-8111-111111111111",
        "payload": {"operation": "runtime.health"},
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


def test_event_outbox_is_durable_idempotent_and_ordered(tmp_path):
    state = RuntimeState(tmp_path / "state.sqlite3")
    event_one = {"event_id": "event-001", "event_type": "started", "payload": {"stage": "received"}}
    event_two = {"event_id": "event-002", "event_type": "completed", "payload": {"summary": "done"}}
    state.queue_event(event_one)
    state.queue_event(event_one)
    state.queue_event(event_two)
    pending = state.pending_events()
    assert [event["event_id"] for event in pending] == ["event-001", "event-002"]
    state.mark_event_sent("event-001")
    assert [event["event_id"] for event in state.pending_events()] == ["event-002"]


def test_running_task_recovery_is_reported_once_and_keeps_task_payload(tmp_path):
    path = tmp_path / "state.sqlite3"
    project = "11111111-1111-4111-8111-111111111111"
    state = RuntimeState(path)
    state.enqueue_message({
        "id": "message-005",
        "cursor": 5,
        "project_id": project,
        "payload": {"task_id": "task-005", "operation": "opencode.run"},
    })
    state.next_task()
    recovered = RuntimeState(path)
    items = recovered.unreported_interrupted_tasks()
    assert len(items) == 1
    assert items[0]["payload"]["task_id"] == "task-005"
    recovered.finish_task(
        "message-005",
        status="interrupted",
        result={"ok": False, "interrupted": True},
    )
    assert recovered.unreported_interrupted_tasks() == []


def test_cancel_queued_task_prevents_worker_from_claiming_it(tmp_path):
    state = RuntimeState(tmp_path / "state.sqlite3")
    state.enqueue_message({
        "id": "message-006",
        "cursor": 6,
        "project_id": "11111111-1111-4111-8111-111111111111",
        "payload": {"task_id": "task-006", "operation": "opencode.run"},
    })
    assert state.cancel_queued_task("task-006") is True
    assert state.task_status("message-006") == "interrupted"
    assert state.next_task() is None
