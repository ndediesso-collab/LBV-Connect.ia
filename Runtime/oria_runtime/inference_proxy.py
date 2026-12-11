from __future__ import annotations

import hmac
import json
import logging
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import httpx

from .secure_store import SecretFile, WindowsDPAPI

logger = logging.getLogger("oria_runtime.inference_proxy")
_MAX_REQUEST_BYTES = 8 * 1024 * 1024


class LocalInferenceProxy:
    """Loopback-only OpenAI-compatible gateway; provider secrets stay on Oria Backend."""

    def __init__(
        self,
        backend_url: str,
        port: int,
        data_dir: Path,
        access_token: Callable[[], str],
        *,
        device_id: str,
        secret_protector=WindowsDPAPI,
    ):
        self.backend_url = backend_url.rstrip("/")
        self.port = int(port)
        self.device_id = str(device_id or "")
        self._access_token = access_token
        self._secret_file = SecretFile(
            data_dir / "secrets" / "inference-proxy-key.dpapi",
            protector=secret_protector,
        )
        if self._secret_file.exists():
            self.api_key = self._secret_file.read().decode("utf-8")
        else:
            self.api_key = secrets.token_urlsafe(48)
            self._secret_file.write(self.api_key.encode("utf-8"))

        self._lock = threading.RLock()
        self._project_id: str | None = None
        self._task_id: str | None = None
        self._agent_id: str | None = None
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._http = httpx.Client(
            timeout=httpx.Timeout(1200.0, connect=15.0),
            follow_redirects=False,
            headers={"User-Agent": "Oria-Runtime-Inference/1"},
        )

    def set_context(self, project_id: str, task_id: str, agent_id: str | None = None) -> None:
        with self._lock:
            self._project_id = str(project_id)
            self._task_id = str(task_id)
            self._agent_id = str(agent_id or "")

    def clear_context(self, task_id: str) -> None:
        with self._lock:
            if self._task_id == str(task_id):
                self._project_id = None
                self._task_id = None
                self._agent_id = None

    def _context(self):
        with self._lock:
            return self._project_id, self._task_id, self._agent_id

    def start(self) -> None:
        if self._server is not None:
            return
        if not self.device_id:
            raise RuntimeError("L'appareil Oria doit être associé avant d'activer la passerelle IA.")
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                logger.info("Passerelle IA locale %s", fmt % args)

            def _send_json(self, status: int, payload: dict) -> None:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)

            def _authorized(self) -> bool:
                supplied = self.headers.get("Authorization", "")
                if supplied.lower().startswith("bearer "):
                    supplied = supplied[7:].strip()
                else:
                    supplied = ""
                return bool(supplied) and hmac.compare_digest(supplied, proxy.api_key)

            def do_GET(self):
                path = urlsplit(self.path).path
                if path != "/v1/models":
                    self._send_json(404, {"error": {"message": "Not found"}})
                    return
                if not self._authorized():
                    self._send_json(401, {"error": {"message": "Unauthorized"}})
                    return
                self._send_json(200, {
                    "object": "list",
                    "data": [{
                        "id": "oria-agent",
                        "object": "model",
                        "created": 0,
                        "owned_by": "oria",
                    }],
                })

            def do_POST(self):
                if urlsplit(self.path).path != "/v1/chat/completions":
                    self._send_json(404, {"error": {"message": "Not found"}})
                    return
                if not self._authorized():
                    self._send_json(401, {"error": {"message": "Unauthorized"}})
                    return

                project_id, task_id, agent_id = proxy._context()
                if not project_id or not task_id:
                    self._send_json(409, {"error": {"message": "No active Oria Code task"}})
                    return

                try:
                    length = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    length = 0
                if length <= 0 or length > _MAX_REQUEST_BYTES:
                    self._send_json(413, {"error": {"message": "Request body too large or empty"}})
                    return
                body = self.rfile.read(length)
                if len(body) != length:
                    self._send_json(400, {"error": {"message": "Incomplete request body"}})
                    return
                try:
                    incoming = json.loads(body)
                except (ValueError, UnicodeDecodeError):
                    self._send_json(400, {"error": {"message": "Invalid JSON"}})
                    return
                if not isinstance(incoming, dict) or incoming.get("stream") is not True:
                    self._send_json(400, {"error": {"message": "Streaming chat completions are required"}})
                    return

                headers_sent = False
                try:
                    token = proxy._access_token()
                    headers = {
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                        "Accept": "text/event-stream",
                        "X-Oria-Device-ID": proxy.device_id,
                        "X-Oria-Project-ID": project_id,
                        "X-Oria-Task-ID": task_id,
                        "X-Oria-Agent-ID": agent_id or "",
                    }
                    with proxy._http.stream(
                        "POST",
                        proxy.backend_url + "/oria-code/runtime/inference/v1/chat/completions",
                        headers=headers,
                        content=body,
                    ) as upstream:
                        self.send_response(upstream.status_code)
                        content_type = upstream.headers.get("content-type", "text/event-stream")
                        self.send_header("Content-Type", content_type)
                        self.send_header("Cache-Control", "no-cache, no-transform")
                        self.send_header("X-Accel-Buffering", "no")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        headers_sent = True
                        for chunk in upstream.iter_raw():
                            if chunk:
                                self.wfile.write(chunk)
                                self.wfile.flush()
                except (httpx.HTTPError, OSError, RuntimeError) as exc:
                    logger.warning("Passerelle IA indisponible (%s).", type(exc).__name__)
                    if not headers_sent:
                        try:
                            self._send_json(502, {"error": {"message": "Oria inference gateway unavailable"}})
                        except OSError:
                            pass

        try:
            self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
            self._server.daemon_threads = True
            self._server.block_on_close = False
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                name="oria-inference-proxy",
                daemon=True,
            )
            self._thread.start()
        except OSError as exc:
            self._server = None
            raise RuntimeError("Le port local de la passerelle Oria est indisponible.") from exc

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        self._http.close()
