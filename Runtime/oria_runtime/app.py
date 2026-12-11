from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from pathlib import Path

import httpx
from uuid import NAMESPACE_URL, uuid4, uuid5

import psutil
import websockets
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from .api import OriaBackendClient, websocket_url
from .config import RuntimeConfig
from .crypto import b64u_decode, b64u_encode, raw_public_key, verify_server_message
from .engine import LocalEngineSupervisor
from .executor import TaskExecutor, safe_project_id
from .opencode_client import OpenCodeClient, OpenCodeError, OpenCodeInterrupted
from .inference_proxy import LocalInferenceProxy
from .secure_store import SecretFile, WindowsDPAPI
from .state import RuntimeState
from .sync import RuntimeSyncEngine

logger = logging.getLogger("oria_runtime")


def decode_opencode_log_item(raw_data: str) -> dict | None:
    """Decode OpenCode SessionLogItemEncoded (JSON text inside the SSE data field)."""
    try:
        value = json.loads(raw_data)
    except (TypeError, ValueError):
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None
    if not isinstance(value, dict):
        return None

    # Some SSE transports preserve the outer {event, data} envelope.
    nested = value.get("data")
    if isinstance(nested, str):
        try:
            decoded = json.loads(nested)
        except (TypeError, ValueError):
            decoded = None
        if isinstance(decoded, dict):
            return decoded
    if isinstance(value.get("payload"), dict):
        return value["payload"]
    return value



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
        self.opencode = OpenCodeClient(
            f"http://127.0.0.1:{config.engine_port}",
            self.engine.password,
            timeout_seconds=max(30, config.max_task_seconds),
        )
        self.inference_proxy = LocalInferenceProxy(
            config.backend_url,
            config.inference_port,
            config.data_dir,
            lambda: self._auth(),
            device_id=config.device_id or "",
        )
        self._active_lock = threading.RLock()
        self._active_task_id: str | None = None
        self._active_project_id: str | None = None
        self._active_session_id: str | None = None
        self._active_cancel_event: threading.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.sync_engine = RuntimeSyncEngine(config, self.state, self.backend, self._load_private_key)
        self._stop = asyncio.Event()
        self._worker_task: asyncio.Task | None = None
        self._sync_task: asyncio.Task | None = None
        self._private_key: Ed25519PrivateKey | None = None
        self._server_public_key: str | None = None

    def close(self):
        self.inference_proxy.stop()
        self.engine.stop()
        self.opencode.close()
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
        self._loop = asyncio.get_running_loop()
        self._private_key = self._load_private_key()
        self.inference_proxy.start()
        self.engine.ensure_started(
            self.config.workspace_root,
            extra_env={"ORIA_CODE_GATEWAY_API_KEY": self.inference_proxy.api_key},
        )
        await self._report_recovered_tasks()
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
                    # Keep the exception class in the summary and the traceback in
                    # the local log so connection failures can be diagnosed without
                    # exposing access tokens or signing keys.
                    logger.exception("Connexion Oria interrompue (%s).", type(exc).__name__)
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
            self.inference_proxy.stop()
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
            await self._flush_event_outbox()
            last_heartbeat = 0.0
            while not self._stop.is_set():
                now = time.monotonic()
                if now - last_heartbeat >= self.config.heartbeat_seconds:
                    await ws.send(json.dumps({"type": "heartbeat"}))
                    await self._flush_event_outbox()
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
            payload = frame.get("payload") if isinstance(frame.get("payload"), dict) else {}
            task_id = str(payload.get("task_id") or "")
            project_id = frame.get("project_id")
            if not task_id:
                await self._post_event(project_id, None, "action_required", {
                    "reason": "cancel_missing_task_id",
                })
                return
            with self._active_lock:
                active = self._active_task_id == task_id
                cancel_event = self._active_cancel_event if active else None
                session_id = self._active_session_id if active else None
                active_project = self._active_project_id if active else None
                if active and cancel_event is not None:
                    cancel_event.set()
            if active:
                if session_id and active_project:
                    workspace = self.config.workspace_root / safe_project_id(active_project)
                    await asyncio.to_thread(self.opencode.interrupt, session_id, workspace)
                await self._post_event(project_id, task_id, "progress", {
                    "source": "runtime",
                    "stage": "cancellation_requested",
                    "message": "Annulation demandée ; OpenCode interrompt la session.",
                })
            else:
                # Persist the request to close the small race where the queue
                # worker has claimed the item but has not published its active ID.
                self.state.request_cancel(task_id)
                cancelled = self.state.cancel_queued_task(task_id)
                if cancelled:
                    self.state.clear_cancel_request(task_id)
                    await self._post_event(project_id, task_id, "cancelled", {
                        "message": "Tâche annulée avant son démarrage.",
                    })
                else:
                    await self._post_event(project_id, task_id, "progress", {
                        "source": "runtime",
                        "stage": "cancellation_pending",
                        "message": "Annulation en attente de prise en compte par le Runtime.",
                    })

    async def _report_recovered_tasks(self) -> None:
        """Mark remote tasks interrupted by an abrupt Runtime process stop."""
        recovered = await asyncio.to_thread(self.state.unreported_interrupted_tasks)
        for task in recovered:
            payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
            task_id = str(payload.get("task_id") or "")
            result = {
                "ok": False,
                "interrupted": True,
                "reason": "runtime_process_stopped_during_execution",
            }
            await asyncio.to_thread(
                self.state.finish_task,
                task["message_id"],
                status="interrupted",
                result=result,
            )
            if task_id:
                await self._post_event(task["project_id"], task_id, "failed", {
                    "message_id": task["message_id"],
                    "error": "Le Runtime s'est arrêté pendant l'exécution. La mission n'a pas été relancée automatiquement.",
                    "message": "Mission interrompue par l'arrêt du Runtime.",
                    "result": result,
                })
        if recovered:
            await self._flush_event_outbox()

    async def _flush_event_outbox(self, limit: int = 100) -> bool:
        if not self.config.device_id:
            return False
        if self._private_key is None:
            try:
                self._private_key = self._load_private_key()
            except Exception:
                return False
        pending = await asyncio.to_thread(self.state.pending_events, limit)
        for event in pending:
            try:
                await asyncio.to_thread(
                    self.backend.post_event,
                    event,
                    self.config.device_id,
                    self._private_key,
                )
                await asyncio.to_thread(
                    self.state.mark_event_sent,
                    str(event.get("event_id") or ""),
                )
            except Exception as exc:
                logger.warning(
                    "Événement Runtime en attente de retransmission (%s).",
                    type(exc).__name__,
                )
                return False
        return await asyncio.to_thread(self.state.pending_event_count) == 0

    async def _task_worker(self):
        while not self._stop.is_set():
            task = self.state.next_task()
            if task is None:
                await asyncio.sleep(0.5)
                continue

            project_id = task["project_id"]
            payload = task["payload"]
            task_id = str(payload.get("task_id") or "")
            cancel_event = threading.Event()
            with self._active_lock:
                self._active_task_id = task_id or None
                self._active_project_id = project_id
                self._active_session_id = None
                self._active_cancel_event = cancel_event

            try:
                if task_id and self.state.is_cancel_requested(task_id):
                    result = {"ok": False, "cancelled": True, "reason": "cancelled_before_start"}
                    self.state.finish_task(task["message_id"], status="interrupted", result=result)
                    await self._post_event(project_id, task_id, "cancelled", {
                        "message_id": task["message_id"],
                        "message": "Mission annulée avant son démarrage.",
                        "result": result,
                    })
                    continue

                started_reported = await self._post_event(project_id, task_id or None, "started", {
                    "message_id": task["message_id"],
                    "stage": "received",
                    "message": "Oria Runtime a reçu la mission.",
                })
                if payload.get("operation") == "opencode.run" and not started_reported:
                    raise RuntimeError(
                        "Le Backend n'a pas confirmé l'événement signé de démarrage. "
                        "La mission reste en attente et aucun appel IA n'a été lancé."
                    )

                # Hydrate only a missing local workspace; the PC remains authoritative.
                await asyncio.to_thread(self.sync_engine.restore_if_missing, project_id)
                if task_id and self.state.is_cancel_requested(task_id):
                    cancel_event.set()

                if payload.get("operation") == "opencode.run":
                    result = await self._run_opencode_task(
                        project_id, task_id, payload, cancel_event
                    )
                    if cancel_event.is_set() or result.get("cancelled"):
                        result["cancelled"] = True
                        final_status = "interrupted"
                        event_type = "cancelled"
                    else:
                        final_status = "completed" if result.get("ok", True) else "failed"
                        event_type = "completed" if final_status == "completed" else "failed"
                else:
                    # Backward compatibility for Runtime maintenance and old queued tasks.
                    result = await asyncio.to_thread(self.executor.execute, project_id, payload)
                    final_status = "completed" if result.get("ok", True) else "failed"
                    event_type = "completed" if final_status == "completed" else "failed"

                try:
                    sync_result = await asyncio.to_thread(self.sync_engine.sync_project, project_id)
                    result["cloud_sync"] = sync_result
                except Exception as sync_exc:
                    result["cloud_sync"] = {"status": "pending", "reason": type(sync_exc).__name__}

                self.state.finish_task(task["message_id"], status=final_status, result=result)
                await self._post_event(project_id, task_id or None, event_type, {
                    "message_id": task["message_id"],
                    "result": result,
                    "message": (
                        result.get("summary")
                        or ("Mission annulée." if event_type == "cancelled" else "Mission terminée.")
                    ),
                    "resources": self._resource_summary(),
                })
            except OpenCodeInterrupted as exc:
                result = {"ok": False, "cancelled": True, "error": str(exc)[:1000]}
                try:
                    result["cloud_sync"] = await asyncio.to_thread(self.sync_engine.sync_project, project_id)
                except Exception as sync_exc:
                    result["cloud_sync"] = {"status": "pending", "reason": type(sync_exc).__name__}
                self.state.finish_task(task["message_id"], status="interrupted", result=result)
                await self._post_event(project_id, task_id or None, "cancelled", {
                    "message_id": task["message_id"],
                    "message": "Mission interrompue par l'utilisateur.",
                    "result": result,
                })
            except Exception as exc:
                was_cancelled = cancel_event.is_set()
                result = {
                    "ok": False,
                    "cancelled": was_cancelled,
                    "error": str(exc)[:1000],
                }
                try:
                    result["cloud_sync"] = await asyncio.to_thread(self.sync_engine.sync_project, project_id)
                except Exception as sync_exc:
                    result["cloud_sync"] = {"status": "pending", "reason": type(sync_exc).__name__}
                final_status = "interrupted" if was_cancelled else "failed"
                self.state.finish_task(task["message_id"], status=final_status, result=result)
                await self._post_event(project_id, task_id or None, "cancelled" if was_cancelled else "failed", {
                    "message_id": task["message_id"],
                    "error": str(exc)[:1000],
                    "message": "Mission interrompue par l'utilisateur." if was_cancelled else "La mission a échoué.",
                })
            finally:
                if task_id:
                    self.inference_proxy.clear_context(task_id)
                    self.state.clear_active_task_session(task_id)
                    self.state.clear_cancel_request(task_id)
                with self._active_lock:
                    if self._active_task_id == task_id:
                        self._active_task_id = None
                        self._active_project_id = None
                        self._active_session_id = None
                        self._active_cancel_event = None

    async def _run_opencode_task(
        self,
        project_id: str,
        task_id: str,
        payload: dict,
        cancel_event: threading.Event,
    ) -> dict:
        prompt = str(payload.get("prompt") or "").strip()
        profile = payload.get("agent") if isinstance(payload.get("agent"), dict) else {}
        selection = payload.get("selection") if isinstance(payload.get("selection"), dict) else {}
        if not prompt or not profile.get("id") or not profile.get("system_prompt"):
            raise RuntimeError("La mission signée Oria ne contient pas un prompt et un profil valides.")
        if cancel_event.is_set():
            raise OpenCodeInterrupted("La mission a été annulée avant la création de session.")

        safe_project = safe_project_id(project_id)
        workspace = (self.config.workspace_root / safe_project).resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        if not workspace.is_relative_to(self.config.workspace_root.resolve()):
            raise RuntimeError("Le workspace local sort du répertoire Oria autorisé.")

        self.inference_proxy.set_context(project_id, task_id, str(profile.get("id") or ""))
        await self._post_event(project_id, task_id, "progress", {
            "source": "runtime",
            "stage": "workspace_ready",
            "message": "Workspace local prêt.",
        })

        previous_session_id = self.state.get_project_session(project_id)
        session_id = await asyncio.to_thread(
            self.opencode.ensure_session,
            project_id,
            workspace,
            profile,
            f"http://127.0.0.1:{self.config.inference_port}/v1",
            self.inference_proxy.api_key,
            previous_session_id,
        )
        if previous_session_id != session_id:
            self.state.set_session_cursor(project_id, "0")
        self.state.set_project_session(project_id, session_id)
        self.state.set_active_task_session(task_id, session_id)
        with self._active_lock:
            self._active_session_id = session_id

        await self._post_event(project_id, task_id, "progress", {
            "source": "opencode",
            "stage": "session_ready",
            "agent": str(profile.get("name") or profile.get("id")),
            "provider": str(selection.get("provider") or ""),
            "model": str(selection.get("oria_model") or ""),
            "message": (
                f"Session OpenCode prête ; agent {profile.get('name') or profile.get('id')}."
            ),
        })

        watcher = asyncio.create_task(
            self._watch_opencode_events(session_id, workspace, project_id, task_id)
        )
        try:
            if cancel_event.is_set():
                await asyncio.to_thread(self.opencode.interrupt, session_id, workspace)
                raise OpenCodeInterrupted("La mission a été annulée avant l'envoi à OpenCode.")
            return await asyncio.to_thread(
                self.opencode.submit_and_wait,
                session_id,
                workspace,
                prompt,
                task_id,
                self.config.max_task_seconds,
                cancel_event,
            )
        finally:
            watcher.cancel()
            try:
                await watcher
            except asyncio.CancelledError:
                pass

    @staticmethod
    def _event_file_path(value) -> str | None:
        if isinstance(value, str):
            candidate = value.replace("\\", "/").strip()
            if (
                candidate
                and not candidate.startswith("/")
                and not any(part in {"", ".", ".."} for part in candidate.split("/"))
                and ":" not in candidate
            ):
                return candidate[:240]
            return None
        if isinstance(value, dict):
            for key in ("filePath", "file_path", "path", "filename", "file"):
                found = OriaRuntime._event_file_path(value.get(key))
                if found:
                    return found
            for nested in value.values():
                found = OriaRuntime._event_file_path(nested)
                if found:
                    return found
        if isinstance(value, list):
            for nested in value[:20]:
                found = OriaRuntime._event_file_path(nested)
                if found:
                    return found
        return None

    async def _watch_opencode_events(
        self,
        session_id: str,
        workspace: Path,
        project_id: str,
        task_id: str,
    ) -> None:
        url = (
            f"http://127.0.0.1:{self.config.engine_port}"
            f"/api/experimental/session/{session_id}/log"
        )
        timeout = httpx.Timeout(None, connect=5.0)
        cursor = self.state.get_session_cursor(project_id)
        try:
            async with httpx.AsyncClient(
                auth=("opencode", self.engine.password),
                timeout=timeout,
                follow_redirects=False,
            ) as client:
                async with client.stream(
                    "GET",
                    url,
                    params={"follow": "true", "after": cursor},
                ) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if self._stop.is_set():
                            return
                        if not line.startswith("data:"):
                            continue
                        event = decode_opencode_log_item(line[5:].strip())
                        if not isinstance(event, dict):
                            continue

                        event_type = str(event.get("type") or event.get("event") or "")
                        event_data = event.get("data") if isinstance(event.get("data"), dict) else {}
                        session_ref = str(event_data.get("sessionID") or event.get("sessionID") or "")
                        durable = event.get("durable") if isinstance(event.get("durable"), dict) else {}
                        sequence = (
                            durable.get("seq")
                            if durable.get("seq") is not None
                            else event.get("seq")
                        )
                        if session_ref and session_ref != session_id:
                            continue

                        lower = event_type.lower()
                        raw_tool = event_data.get("name") or event_data.get("tool") or event_data.get("id")
                        if isinstance(raw_tool, dict):
                            raw_tool = raw_tool.get("name") or raw_tool.get("id")
                        tool = str(raw_tool)[:80] if raw_tool else None
                        shell = event_data.get("shell") if isinstance(event_data.get("shell"), dict) else {}
                        shell_command = str(shell.get("command") or "").strip()
                        file_path = self._event_file_path(event_data)
                        changed_files = event_data.get("files")
                        if isinstance(changed_files, list):
                            clean_files = [
                                path for path in (
                                    self._event_file_path(item) for item in changed_files[:20]
                                ) if path
                            ]
                            if clean_files:
                                file_path = clean_files[0]

                        if lower.startswith("session.tool."):
                            stage = "tool"
                            message = f"OpenCode utilise l'outil {tool or 'de développement'}."
                        elif lower.startswith("session.shell."):
                            stage = "execution"
                            message = (
                                f"Commande : {shell_command[:180]}"
                                if shell_command else "OpenCode exécute une commande dans le projet."
                            )
                        elif lower.startswith("session.execution."):
                            stage = "execution"
                            message = "OpenCode fait évoluer l'exécution de la mission."
                        elif lower.startswith("session.step."):
                            stage = "step"
                            message = "L'agent Oria analyse et développe."
                        elif lower.startswith("session.text.") or lower.startswith("session.reasoning."):
                            stage = "step"
                            message = "L'agent Oria rédige et affine sa réponse."
                        elif lower == "filesystem.changed":
                            stage = "file"
                            change = str(event_data.get("event") or "change")
                            message = {
                                "add": "OpenCode a créé un fichier.",
                                "unlink": "OpenCode a supprimé un fichier.",
                                "change": "OpenCode a modifié un fichier.",
                            }.get(change, "Le système de fichiers du projet a changé.")
                        else:
                            continue

                        event_payload = {
                            "source": "opencode",
                            "stage": stage,
                            "event_type": event_type[:100],
                            "tool": tool,
                            "command": shell_command[:180] if shell_command else None,
                            "file": file_path,
                            "files": clean_files[:20] if isinstance(changed_files, list) else [],
                            "message": message,
                            "sequence": str(sequence) if sequence is not None else None,
                        }
                        # Derive a stable event UUID from OpenCode's durable sequence.
                        # Replayed log rows after a network interruption then deduplicate.
                        event_id = None
                        if sequence is not None:
                            event_id = str(uuid5(
                                NAMESPACE_URL,
                                f"oria-code-opencode:{self.config.device_id}:{session_id}:{sequence}",
                            ))
                        delivered = await self._post_event(
                            project_id, task_id, "progress", event_payload, event_id=event_id
                        )
                        if delivered and sequence is not None:
                            self.state.set_session_cursor(project_id, str(sequence))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.info("Flux d'activité OpenCode indisponible (%s).", type(exc).__name__)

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

    async def _post_event(
        self,
        project_id,
        task_id,
        event_type: str,
        payload: dict,
        *,
        event_id: str | None = None,
    ) -> bool:
        event_id = str(event_id or uuid4())
        try:
            if self._private_key is None:
                self._private_key = self._load_private_key()
            event = {
                "event_id": event_id,
                "device_id": self.config.device_id,
                "project_id": project_id,
                "task_id": task_id,
                "event_type": event_type,
                "payload": payload,
            }
            # Persist before sending so network loss cannot silently erase the timeline.
            await asyncio.to_thread(self.state.queue_event, event)
            return await self._flush_event_outbox()
        except Exception as exc:
            logger.warning("Événement Runtime non conservé (%s).", type(exc).__name__)
            return False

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
