from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any


class RuntimeState:
    """Durable local cursor, task inbox and exactly-once scheduling guard."""

    def __init__(self, database_path: str | Path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init()

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _init(self):
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runtime_kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runtime_tasks (
                    message_id TEXT PRIMARY KEY,
                    cursor INTEGER NOT NULL,
                    project_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','interrupted')),
                    result_json TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS runtime_tasks_queue_idx ON runtime_tasks(status, created_at);
                CREATE TABLE IF NOT EXISTS runtime_event_outbox (
                    event_id TEXT PRIMARY KEY,
                    event_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS runtime_event_outbox_created_idx
                    ON runtime_event_outbox(created_at);
            """)
            # A process that died while a task was running must never silently repeat it.
            db.execute("UPDATE runtime_tasks SET status='interrupted', updated_at=CURRENT_TIMESTAMP WHERE status='running'")

    def get_int(self, key: str, default: int = 0) -> int:
        with self._connect() as db:
            row = db.execute("SELECT value FROM runtime_kv WHERE key=?", (key,)).fetchone()
            try:
                return int(row[0]) if row else default
            except (TypeError, ValueError):
                return default

    def set_value(self, key: str, value: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO runtime_kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def set_int(self, key: str, value: int) -> None:
        self.set_value(key, str(int(value)))

    def get_value(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT value FROM runtime_kv WHERE key=?", (key,)).fetchone()
            return str(row[0]) if row else default

    def get_project_session(self, project_id: str) -> str | None:
        return self.get_value(f"opencode:project:{project_id}:session")

    def set_project_session(self, project_id: str, session_id: str) -> None:
        self.set_value(f"opencode:project:{project_id}:session", session_id)

    def get_session_cursor(self, project_id: str) -> str:
        return self.get_value(f"opencode:project:{project_id}:event_cursor", "0") or "0"

    def set_session_cursor(self, project_id: str, cursor: str) -> None:
        value = str(cursor or "").strip()
        if value and len(value) <= 128:
            self.set_value(f"opencode:project:{project_id}:event_cursor", value)

    def set_active_task_session(self, task_id: str, session_id: str) -> None:
        self.set_value(f"opencode:task:{task_id}:session", session_id)

    def get_active_task_session(self, task_id: str) -> str | None:
        return self.get_value(f"opencode:task:{task_id}:session")

    def clear_active_task_session(self, task_id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM runtime_kv WHERE key=?", (f"opencode:task:{task_id}:session",))

    def request_cancel(self, task_id: str) -> None:
        self.set_value(f"opencode:task:{task_id}:cancel_requested", "1")

    def is_cancel_requested(self, task_id: str) -> bool:
        return self.get_value(f"opencode:task:{task_id}:cancel_requested") == "1"

    def clear_cancel_request(self, task_id: str) -> None:
        with self._connect() as db:
            db.execute(
                "DELETE FROM runtime_kv WHERE key=?",
                (f"opencode:task:{task_id}:cancel_requested",),
            )

    def cancel_queued_task(self, task_id: str) -> bool:
        target = str(task_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT message_id, payload_json FROM runtime_tasks WHERE status='queued'"
            ).fetchall()
            matches: list[str] = []
            for row in rows:
                try:
                    payload = json.loads(row["payload_json"])
                except (TypeError, ValueError):
                    continue
                if str(payload.get("task_id") or "") == target:
                    matches.append(str(row["message_id"]))
            for message_id in matches:
                db.execute(
                    "UPDATE runtime_tasks SET status='interrupted', result_json=?, updated_at=CURRENT_TIMESTAMP WHERE message_id=? AND status='queued'",
                    (
                        json.dumps({"ok": False, "cancelled": True, "reason": "cancelled_before_start"}),
                        message_id,
                    ),
                )
            db.commit()
            return bool(matches)

    def enqueue_message(self, message: dict[str, Any]) -> bool:
        message_id = str(message.get("id") or "")
        project_id = str(message.get("project_id") or "")
        payload = message.get("payload") if isinstance(message.get("payload"), dict) else {}
        cursor = int(message.get("cursor") or 0)
        if not message_id or not project_id or cursor < 1:
            raise ValueError("Message de tâche incomplet.")
        with self._connect() as db:
            cur = db.execute(
                "INSERT OR IGNORE INTO runtime_tasks(message_id,cursor,project_id,payload_json,status) VALUES(?,?,?,?, 'queued')",
                (message_id, cursor, project_id, json.dumps(payload, ensure_ascii=False, separators=(",", ":"))),
            )
            return cur.rowcount == 1

    def next_task(self) -> dict[str, Any] | None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM runtime_tasks WHERE status='queued' ORDER BY cursor LIMIT 1").fetchone()
            if row is None:
                db.commit()
                return None
            db.execute("UPDATE runtime_tasks SET status='running', updated_at=CURRENT_TIMESTAMP WHERE message_id=? AND status='queued'", (row["message_id"],))
            db.commit()
            return {
                "message_id": row["message_id"], "cursor": row["cursor"],
                "project_id": row["project_id"], "payload": json.loads(row["payload_json"]),
            }

    def finish_task(self, message_id: str, *, status: str, result: dict[str, Any]) -> None:
        if status not in {"completed", "failed", "interrupted"}:
            raise ValueError("Statut de tâche local invalide.")
        with self._connect() as db:
            db.execute(
                "UPDATE runtime_tasks SET status=?, result_json=?, updated_at=CURRENT_TIMESTAMP WHERE message_id=?",
                (status, json.dumps(result, ensure_ascii=False, separators=(",", ":")), message_id),
            )

    def task_status(self, message_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT status FROM runtime_tasks WHERE message_id=?", (message_id,)).fetchone()
            return str(row[0]) if row else None

    def queue_event(self, event: dict[str, Any]) -> None:
        event_id = str(event.get("event_id") or "")
        if not event_id:
            raise ValueError("Un événement Runtime doit avoir un identifiant.")
        payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        if len(payload.encode("utf-8")) > 72 * 1024:
            raise ValueError("Événement Runtime trop volumineux.")
        with self._connect() as db:
            db.execute(
                "INSERT OR IGNORE INTO runtime_event_outbox(event_id,event_json) VALUES(?,?)",
                (event_id, payload),
            )

    def pending_events(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT event_id,event_json FROM runtime_event_outbox "
                "ORDER BY created_at, rowid LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            result: list[dict[str, Any]] = []
            for row in rows:
                try:
                    event = json.loads(row["event_json"])
                except (TypeError, ValueError):
                    continue
                if isinstance(event, dict):
                    result.append(event)
            return result

    def mark_event_sent(self, event_id: str) -> None:
        with self._connect() as db:
            db.execute(
                "DELETE FROM runtime_event_outbox WHERE event_id=?",
                (str(event_id),),
            )

    def pending_event_count(self) -> int:
        with self._connect() as db:
            row = db.execute("SELECT COUNT(*) FROM runtime_event_outbox").fetchone()
            return int(row[0]) if row else 0

    def unreported_interrupted_tasks(self, limit: int = 100) -> list[dict[str, Any]]:
        """Recover tasks that were running when the Runtime process stopped."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT message_id,project_id,payload_json FROM runtime_tasks "
                "WHERE status='interrupted' AND result_json IS NULL "
                "ORDER BY updated_at LIMIT ?",
                (max(1, min(int(limit), 500)),),
            ).fetchall()
            recovered: list[dict[str, Any]] = []
            for row in rows:
                try:
                    payload = json.loads(row["payload_json"])
                except (TypeError, ValueError):
                    continue
                recovered.append({
                    "message_id": str(row["message_id"]),
                    "project_id": str(row["project_id"]),
                    "payload": payload if isinstance(payload, dict) else {},
                })
            return recovered

    def tracked_projects(self) -> list[str]:
        """Projects ready for autosync; never checkpoint a project mid-task."""
        with self._connect() as db:
            rows = db.execute("""
                SELECT DISTINCT finished.project_id
                  FROM runtime_tasks AS finished
                 WHERE finished.status IN ('completed','failed','interrupted')
                   AND NOT EXISTS (
                       SELECT 1 FROM runtime_tasks AS active
                        WHERE active.project_id = finished.project_id
                          AND active.status IN ('queued','running')
                   )
                 ORDER BY finished.project_id
            """).fetchall()
            return [str(row[0]) for row in rows]
