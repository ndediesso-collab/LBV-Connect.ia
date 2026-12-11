from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psutil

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

    def _resolve_executable(self) -> str | None:
        configured = Path(self.command).expanduser()
        if configured.is_absolute() and configured.is_file():
            return str(configured.resolve())
        executable_root = Path(sys.executable).resolve().parent
        candidates = (
            executable_root / "tools" / "engine" / "opencode.exe",
            executable_root / "tools" / "engine" / "opencode",
            executable_root.parent / "tools" / "engine" / "opencode.exe",
        )
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate.resolve())
        return shutil.which(self.command)

    def _stop_orphaned_engine(self, executable: str) -> bool:
        """Stop only an orphaned OpenCode process launched from this packaged binary."""
        expected = os.path.normcase(str(Path(executable).resolve()))
        matched: list[psutil.Process] = []
        for process in psutil.process_iter(["pid", "exe", "cmdline"]):
            try:
                actual = process.info.get("exe")
                command = process.info.get("cmdline") or []
                if not actual or os.path.normcase(str(Path(actual).resolve())) != expected:
                    continue
                if "serve" not in command or "--port" not in command or str(self.port) not in command:
                    continue
                matched.append(process)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        if not matched:
            return False

        targets: dict[int, psutil.Process] = {}
        for root in matched:
            try:
                targets[root.pid] = root
                for child in root.children(recursive=True):
                    targets[child.pid] = child
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        processes = list(targets.values())
        for process in processes:
            try:
                process.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        _gone, alive = psutil.wait_procs(processes, timeout=3)
        for process in alive:
            try:
                process.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        if alive:
            psutil.wait_procs(alive, timeout=3)
        self.process = None
        return True

    def ensure_started(
        self, workspace_root: Path, timeout_seconds: int = 40,
        extra_env: dict[str, str] | None = None,
    ) -> dict:
        executable = self._resolve_executable()
        if not executable:
            raise RuntimeError("OpenCode intégré est introuvable. Réinstalle Oria Runtime.")
        if self._healthy():
            if self.process is not None and self.process.poll() is None:
                return {"healthy": True, "managed_by_this_process": True, "port": self.port}
            if not self._stop_orphaned_engine(executable):
                raise RuntimeError(
                    "Un serveur OpenCode répond déjà, mais Oria ne peut pas confirmer qu'il "
                    "s'agit de son exécutable intégré. Ferme ce serveur puis relance Oria Runtime."
                )
            deadline = time.monotonic() + 8
            while self._port_open() and time.monotonic() < deadline:
                time.sleep(0.2)
        if self._port_open():
            raise RuntimeError("Le port local Oria est déjà utilisé par un processus non reconnu.")
        env = os.environ.copy()
        # OpenCode is deliberately limited to Oria's local gateway. Never
        # inherit provider API credentials that might exist in the user's shell.
        for secret_name in (
            "OPENAI_API_KEY", "OPENAI_KEY", "OPENROUTER_API_KEY",
            "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
            "AZURE_OPENAI_API_KEY",
        ):
            env.pop(secret_name, None)
        env["OPENCODE_PASSWORD"] = self.password
        for key, value in (extra_env or {}).items():
            if key.startswith("ORIA_CODE_"):
                env[key] = str(value)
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
