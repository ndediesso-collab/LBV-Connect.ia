from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from uuid import uuid4

import psutil
import websockets
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from .api import OriaBackendClient, websocket_url
from .config import RuntimeConfig
from .crypto import b64u_decode, b64u_encode, raw_public_key, verify_server_message
from .engine import LocalEngineSupervisor
from .executor import TaskExecutor
from .secure_store import SecretFile, WindowsDPAPI
from .state import RuntimeState
from .sync import RuntimeSyncEngine

logger = logging.getLogger("oria_runtime")


class OriaRuntime:
    def __init__(self, config: RuntimeConfig):
        self.config = config
        self.config.data_dir.mkdir(parents=True, exist_ok=True)
        self.config.workspace_root.mkdir(parents=True, exist_ok=True)
        self.state = RuntimeState(config.data_dir / "runtime-state.sqlite3")
        self.private_key_file = SecretFile(config.data_dir / "secrets" / "device-key.dpapi")
        self.server_key_file = SecretFile(config.data_dir / "secrets" / "server-signing-key.dpapi")
        self.backend = OriaBackendClient(config.backend_url)
        self.executor = TaskExecutor(config)
        self.engine = LocalEngineSupervisor(config.engine_command, config.engine_port, config.data_dir)
        self.sync_engine = RuntimeSyncEngine(config, self.state, self.backend, self._load_private_key)
        self._stop = asyncio.Event()
        self._worker_task: asyncio.Task | None = None
        self._sync_task: asyncio.Task | None = None
        self._private_key: Ed25519PrivateKey | None = None
        self._server_public_key: str | None = None

    def close(self):
        self.engine.stop()
        self.backend.close()

    def _load_private_key(self) -> Ed25519PrivateKey:
        if not self.private_key_file.exists():
            raise RuntimeError("Cet ordinateur n'est pas encore associé à Oria.")
        raw = self.private_key_file.read()
        if len(raw) != 32:
            raise RuntimeError("La clé sécurisée de cet ordinateur est invalide.")
        return Ed25519PrivateKey.from_private_bytes(raw)

    def enroll(self, enrollment_token: str) -> dict:
        if os.name != "nt":
            raise RuntimeError("L'association du Runtime nécessite Windows.")
        if not self.private_key_file.exists():
            key = Ed25519PrivateKey.generate()
            raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
            self.private_key_file.write(raw)
        key = self._load_private_key()
        device = self.backend.enroll(enrollment_token, self.config.device_name, key, self.config.runtime_version)
        config_path = self.config.data_dir / "runtime.json"
        payload = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
        payload["device_id"] = str(device["id"])
        payload.setdefault("backend_url", self.config.backend_url)
        payload.setdefault("data_dir", str(self.config.data_dir))
        payload.setdefault("workspace_root", str(self.config.workspace_root))
        config_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return device

    def _auth(self, *, force: bool = False) -> str:
        if not self.config.device_id:
            raise RuntimeError("Aucun appareil n'est associé à cette installation Oria.")
        if self._private_key is None:
            self._private_key = self._load_private_key()
        token = self.backend.access_token(self.config.device_id, self._private_key, force=force)
        server_key = self.backend.server_public_key
        if not server_key:
            raise RuntimeError("La clé de signature du serveur Oria est absente.")
        if self.server_key_file.exists():
            pinned = self.server_key_file.read().decode("ascii")
            if pinned != server_key:
                raise RuntimeError("La clé de sécurité du serveur Oria a changé. Une vérification administrateur est nécessaire.")
        else:
            self.server_key_file.write(server_key.encode("ascii"))
        self._server_public_key = server_key
        return token

    async def run(self):
        if os.name != "nt":
            raise RuntimeError("Oria Runtime prend actuellement en charge Windows uniquement.")
        if not self.config.device_id:
            raise RuntimeError("Associe d'abord cet ordinateur à ton compte Oria.")
        self.engine.ensure_started(self.config.workspace_root)
        self._private_key = self._load_private_key()
        self._worker_task = asyncio.create_task(self._task_worker())
        self._sync_task = asyncio.create_task(self._sync_worker())
        delay = 2
        try:
            while not self._stop.is_set():
                try:
                    await self._connect_once()
                    delay = 2
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Connexion Oria interrompue (%s).", type(exc).__name__)
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 30)
        finally:
            for background_task in (self._worker_task, self._sync_task):
                if background_task:
                    background_task.cancel()
                    try:
                        await background_task
                    except asyncio.CancelledError:
                        pass
            self.engine.stop()

    async def stop(self):
        self._stop.set()

    async def _connect_once(self):
        token = self._auth(force=True)
        url = websocket_url(self.config.backend_url)
        async with websockets.connect(
            url, open_timeout=15, close_timeout=5, ping_interval=20,
            ping_timeout=20, max_size=1024 * 1024, additional_headers={"User-Agent": "Oria-Runtime/0.1"},
        ) as ws:
            await ws.send(json.dumps({"type": "authenticate", "access_token": token}))
            raw_ready = await asyncio.wait_for(ws.recv(), timeout=10)
            ready = json.loads(raw_ready)
            if not isinstance(ready, dict) or ready.get("type") != "ready" or int(ready.get("protocol") or 0) != 1:
                raise RuntimeError("Le canal sécurisé Oria n'a pas confirmé la connexion.")
            last_heartbeat = 0.0
            while not self._stop.is_set():
                now = time.monotonic()
                if now - last_heartbeat >= self.config.heartbeat_seconds:
                    await ws.send(json.dumps({"type": "heartbeat"}))
                    last_heartbeat = now
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue
                frame = json.loads(raw)
                if not isinstance(frame, dict):
                    raise RuntimeError("Le serveur Oria a envoyé un message invalide.")
                if frame.get("type") == "heartbeat_ack" or frame.get("type") == "ack_confirmed":
                    continue
                if frame.get("type") != "message":
                    raise RuntimeError("Le serveur Oria a envoyé un type de message non pris en charge.")
                self._accept_server_message(frame)
                message_type = frame.get("message_type")
                if message_type == "task":
                    # Persist locally before acknowledging; a restart can resume the local queue.
                    self.state.enqueue_message(frame)
                    await ws.send(json.dumps({"type": "ack", "cursor": int(frame["cursor"])}))
                elif message_type in {"ping", "runtime_config", "shutdown", "cancel"}:
                    await self._handle_control_message(frame)
                    await ws.send(json.dumps({"type": "ack", "cursor": int(frame["cursor"])}))
                else:
                    raise RuntimeError("Le serveur Oria a demandé une opération inconnue.")

    def _accept_server_message(self, frame: dict):
        frame["device_id"] = self.config.device_id
        if not self._server_public_key:
            self._auth()
        verify_server_message(self._server_public_key or "", frame)
        cursor = frame.get("cursor")
        if isinstance(cursor, bool) or not isinstance(cursor, int) or cursor < 1:
            raise RuntimeError("Curseur Runtime invalide.")

    async def _handle_control_message(self, frame: dict):
        kind = frame.get("message_type")
        if kind == "ping":
            await self._post_event(None, None, "heartbeat", {"ok": True})
        elif kind == "shutdown":
            self._stop.set()
        elif kind == "runtime_config":
            # Runtime configuration changes are intentionally not accepted in this first executor slice.
            await self._post_event(None, None, "action_required", {"reason": "runtime_config_update_requires_local_review"})
        elif kind == "cancel":
            await self._post_event(frame.get("project_id"), frame.get("payload", {}).get("task_id"), "action_required", {"reason": "task_cancellation_not_yet_supported"})

    async def _task_worker(self):
        while not self._stop.is_set():
            task = self.state.next_task()
            if task is None:
                await asyncio.sleep(0.5)
                continue
            project_id = task["project_id"]
            payload = task["payload"]
            task_id = payload.get("task_id")
            await self._post_event(project_id, task_id, "started", {"message_id": task["message_id"]})
            try:
                # A replacement PC hydrates the last confirmed cloud state before executing new work.
                await asyncio.to_thread(self.sync_engine.restore_if_missing, project_id)
                result = await asyncio.to_thread(self.executor.execute, project_id, payload)
                final_status = "completed" if result.get("ok", True) else "failed"
                try:
                    # Even a failed build/test may have changed useful source files.
                    # Persist the resulting workspace before reporting task completion.
                    sync_result = await asyncio.to_thread(self.sync_engine.sync_project, project_id)
                    result["cloud_sync"] = sync_result
                except Exception as sync_exc:
                    result["cloud_sync"] = {"status": "pending", "reason": type(sync_exc).__name__}
                self.state.finish_task(task["message_id"], status=final_status, result=result)
                event_type = "completed" if final_status == "completed" else "failed"
                await self._post_event(project_id, task_id, event_type, {
                    "message_id": task["message_id"],
                    "result": result,
                    "resources": self._resource_summary(),
                })
            except Exception as exc:
                result = {"ok": False, "error": str(exc)[:1000]}
                try:
                    result["cloud_sync"] = await asyncio.to_thread(self.sync_engine.sync_project, project_id)
                except Exception as sync_exc:
                    result["cloud_sync"] = {"status": "pending", "reason": type(sync_exc).__name__}
                self.state.finish_task(task["message_id"], status="failed", result=result)
                await self._post_event(project_id, task_id, "failed", {
                    "message_id": task["message_id"], "error": str(exc)[:1000],
                })

    async def _sync_worker(self):
        while not self._stop.is_set():
            for project_id in self.state.tracked_projects():
                if self._stop.is_set():
                    break
                try:
                    await asyncio.to_thread(self.sync_engine.sync_project, project_id)
                except Exception as exc:
                    logger.warning("Synchronisation locale en attente (%s).", type(exc).__name__)
            await asyncio.sleep(self.config.sync_interval_seconds)

    async def _post_event(self, project_id, task_id, event_type: str, payload: dict):
        try:
            if self._private_key is None:
                self._private_key = self._load_private_key()
            event = {
                "event_id": str(uuid4()),
                "device_id": self.config.device_id,
                "project_id": project_id,
                "task_id": task_id,
                "event_type": event_type,
                "payload": payload,
            }
            await asyncio.to_thread(self.backend.post_event, event, self.config.device_id, self._private_key)
        except Exception as exc:
            # A task remains locally recorded even when reporting is temporarily unavailable.
            logger.warning("Événement Runtime non transmis (%s).", type(exc).__name__)

    @staticmethod
    def _resource_summary():
        try:
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage(str(Path.home()))
            battery = psutil.sensors_battery()
            return {
                "cpu_percent": round(psutil.cpu_percent(interval=None), 1),
                "memory_percent": round(memory.percent, 1),
                "disk_free_bytes": int(disk.free),
                "battery_percent": round(battery.percent, 1) if battery else None,
                "on_ac_power": bool(battery.power_plugged) if battery else None,
            }
        except Exception:
            return {}
