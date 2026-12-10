from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx

from .secure_store import SecretFile, WindowsDPAPI


class LocalEngineSupervisor:
    """Starts the private local execution API on loopback only."""

    def __init__(
        self, command: str, port: int, data_dir: Path, *,
        health_transport: httpx.BaseTransport | None = None,
        secret_protector=WindowsDPAPI,
    ):
        self.command = command
        self.port = port
        self.data_dir = data_dir
        self.health_transport = health_transport
        self.process: subprocess.Popen | None = None
        self.password_file = SecretFile(
            data_dir / "secrets" / "engine-password.dpapi", protector=secret_protector
        )
        self.password = self._get_password()

    def _get_password(self) -> str:
        if self.password_file.exists():
            return self.password_file.read().decode("utf-8")
        value = secrets.token_urlsafe(40)
        self.password_file.write(value.encode("utf-8"))
        return value

    def ensure_started(self, workspace_root: Path, timeout_seconds: int = 40) -> dict:
        executable = shutil.which(self.command)
        if not executable:
            raise RuntimeError("Le composant local de construction n'est pas installé. Réinstalle Oria Runtime.")
        if self._healthy():
            return {"healthy": True, "managed_by_this_process": False, "port": self.port}
        if self._port_open():
            raise RuntimeError("Le port local Oria est déjà utilisé par un processus non reconnu.")
        env = os.environ.copy()
        env["OPENCODE_PASSWORD"] = self.password
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        arguments = [executable, "serve", "--hostname", "127.0.0.1", "--port", str(self.port)]
        if os.name == "nt" and executable.lower().endswith((".cmd", ".bat")):
            # npm installs a Windows command shim; run only this trusted shim via cmd.exe.
            arguments = [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", *arguments]
        self.process = subprocess.Popen(
            arguments, cwd=str(workspace_root), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=creationflags, shell=False,
        )
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError("Le service local Oria n'a pas pu démarrer.")
            if self._healthy():
                return {"healthy": True, "managed_by_this_process": True, "port": self.port}
            time.sleep(0.5)
        self.stop()
        raise RuntimeError("Le service local Oria n'a pas répondu dans le délai prévu.")

    def _healthy(self) -> bool:
        try:
            # V2 readiness is signalled by HTTP 200 from /api/info. The
            # response carries server metadata and does not expose a `healthy`
            # boolean; legacy /global/health belongs to the older API surface.
            with httpx.Client(
                auth=("opencode", self.password), timeout=2.0,
                follow_redirects=False, transport=self.health_transport,
            ) as client:
                response = client.get(f"http://127.0.0.1:{self.port}/api/info")
            if response.status_code != 200:
                return False
            data = response.json()
            return isinstance(data, dict)
        except Exception:
            return False

    def _port_open(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            return sock.connect_ex(("127.0.0.1", self.port)) == 0

    def stop(self):
        if self.process is None or self.process.poll() is not None:
            self.process = None
            return
        if os.name == "nt":
            # Stop the private server child as well as the Windows command shim.
            subprocess.run(
                ["taskkill.exe", "/PID", str(self.process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=8, check=False,
            )
        else:
            self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=3)
        self.process = None
