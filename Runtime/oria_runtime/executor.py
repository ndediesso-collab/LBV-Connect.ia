from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

from .config import RuntimeConfig

_ALLOWED_EXECUTABLES = {
    "node", "npm", "pnpm", "yarn", "python", "py", "pytest", "pip", "uv",
    "git", "dotnet", "cargo", "go", "java", "javac", "php", "composer",
}
_BLOCKED_ARGS = {"-encodedcommand", "-enc", "-command", "/c", "/k"}


def safe_project_id(value: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError("Identifiant de projet Runtime invalide.") from exc


def safe_relative_path(value: str) -> str:
    raw = str(value or "").replace("\\", "/")
    if not raw or raw.startswith("/") or "\x00" in raw or ":" in raw:
        raise ValueError("Un chemin relatif au projet est requis.")
    parts = raw.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError("Le chemin relatif au projet est invalide.")
    return PurePosixPath(*parts).as_posix()


def _assert_inside(root: Path, target: Path):
    resolved_root = root.resolve(strict=True)
    resolved_target = target.resolve(strict=False)
    if not resolved_target.is_relative_to(resolved_root):
        raise ValueError("Le chemin demandé sort du workspace autorisé.")
    current = root
    try:
        relative = target.relative_to(root)
    except ValueError as exc:
        raise ValueError("Le chemin demandé sort du workspace autorisé.") from exc
    for part in relative.parts:
        current = current / part
        is_junction = getattr(current, "is_junction", None)
        if current.is_symlink() or (is_junction and is_junction()):
            raise ValueError("Les liens symboliques ne sont pas autorisés dans cette opération.")


class TaskExecutor:
    def __init__(self, config: RuntimeConfig):
        self.config = config
        self.config.workspace_root.mkdir(parents=True, exist_ok=True)
        self._active_lock = threading.RLock()
        self._active_process: subprocess.Popen | None = None

    def cancel_active(self) -> None:
        """Terminate the currently running child when the server-side lease is lost."""
        with self._active_lock:
            process = self._active_process
        if process is not None and process.poll() is None:
            self._terminate_process_tree(process)

    def execute(
        self,
        project_id: str,
        payload: dict[str, Any],
        cancel_event=None,
    ) -> dict[str, Any]:
        project = safe_project_id(project_id)
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Le verrou d'écriture du projet est perdu ; la tâche n'a pas démarré.")
        operation = str(payload.get("operation") or "").strip()
        workspace = self.config.workspace_root / project
        workspace.mkdir(parents=True, exist_ok=True)
        if operation == "runtime.health":
            return {"ok": True, "operation": operation, "workspace_ready": workspace.is_dir()}
        if operation == "workspace.ensure":
            return {"ok": True, "operation": operation, "workspace_ready": workspace.is_dir()}
        if operation == "workspace.write_file":
            return self._write_file(workspace, payload)
        if operation == "workspace.delete_file":
            return self._delete_file(workspace, payload)
        if operation == "process.run":
            return self._run_process(workspace, payload, cancel_event=cancel_event)
        if operation == "workspace.apply_plan":
            return self._apply_plan(workspace, payload, cancel_event=cancel_event)
        raise ValueError("Cette opération n'est pas prise en charge par cette version du Runtime.")

    def _write_file(self, workspace: Path, payload: dict[str, Any]) -> dict[str, Any]:
        relative = safe_relative_path(payload.get("path"))
        content_b64 = payload.get("content_base64")
        if not isinstance(content_b64, str) or len(content_b64) > 14 * 1024 * 1024:
            raise ValueError("Le contenu du fichier est invalide ou trop volumineux.")
        try:
            content = base64.b64decode(content_b64, validate=True)
        except Exception as exc:
            raise ValueError("Le contenu encodé du fichier est invalide.") from exc
        if len(content) > 10 * 1024 * 1024:
            raise ValueError("Le fichier dépasse la limite de 10 Mo pour cette opération.")
        target = workspace / Path(*PurePosixPath(relative).parts)
        _assert_inside(workspace, target)
        target.parent.mkdir(parents=True, exist_ok=True)
        _assert_inside(workspace, target)
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".oria-", suffix=".tmp", delete=False) as handle:
            temp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.replace(temp_path, target)
        finally:
            temp_path.unlink(missing_ok=True)
        return {"ok": True, "operation": "workspace.write_file", "path": relative, "size": len(content)}

    def _delete_file(self, workspace: Path, payload: dict[str, Any]) -> dict[str, Any]:
        relative = safe_relative_path(payload.get("path"))
        target = workspace / Path(*PurePosixPath(relative).parts)
        _assert_inside(workspace, target)
        if target.is_file():
            target.unlink()
            return {"ok": True, "operation": "workspace.delete_file", "path": relative, "deleted": True}
        if target.exists():
            raise ValueError("Cette opération ne supprime que des fichiers ordinaires.")
        return {"ok": True, "operation": "workspace.delete_file", "path": relative, "deleted": False}

    @staticmethod
    def _build_process_command(executable: str, args: list[str], *, windows: bool | None = None) -> list[str]:
        is_windows = os.name == "nt" if windows is None else windows
        if is_windows and executable.lower().endswith((".cmd", ".bat")):
            # Windows command shims need cmd.exe even though Popen remains
            # shell=False. Reject cmd metacharacters before passing arguments
            # through the fixed, trusted command interpreter.
            if any(re.search(r"[\r\n&|<>^()%!\"]", item) for item in args):
                raise ValueError("Un argument contient un caractère de commande Windows interdit.")
            command_interpreter = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
            return [command_interpreter, "/d", "/c", executable, *args]
        return [executable, *args]

    @staticmethod
    def _terminate_process_tree(process: subprocess.Popen) -> None:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=8, check=False,
                )
                return
            except Exception:
                pass
        process.terminate()

    @staticmethod
    def _agent_plan_path(value: Any) -> str:
        relative = safe_relative_path(str(value or ""))
        parts = [part.lower() for part in PurePosixPath(relative).parts]
        blocked = {".git", ".ssh", ".aws", ".azure", ".kube", ".docker", "node_modules", "vendor", ".venv", "venv", "env"}
        if any(part in blocked for part in parts):
            raise ValueError("Le plan tente de modifier un dossier protégé.")
        filename = parts[-1]
        if filename in {".env", ".npmrc", ".netrc", ".pypirc", "id_rsa", "id_ed25519", "credentials.json", "service-account.json", "secrets.json"}:
            raise ValueError("Le Runtime refuse de modifier un secret.")
        if filename.startswith(".env.") and filename not in {".env.example", ".env.sample", ".env.template"}:
            raise ValueError("Le Runtime refuse de modifier un fichier secret.")
        if PurePosixPath(filename).suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}:
            raise ValueError("Le Runtime refuse de modifier une clé ou un certificat privé.")
        if any(token in filename for token in ("access_token", "refresh_token", "private_key", "private-key", "credential")):
            raise ValueError("Le Runtime refuse un fichier sensible.")
        return relative

    def _apply_plan(self, workspace: Path, payload: dict[str, Any], cancel_event=None) -> dict[str, Any]:
        plan = payload.get("plan")
        if not isinstance(plan, dict) or set(plan) != {"summary", "files", "delete_files", "commands", "notes"}:
            raise ValueError("Le plan Oria transmis au Runtime est invalide.")
        expected_hash = payload.get("plan_sha256")
        if expected_hash is not None:
            canonical = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
            actual_hash = hashlib.sha256(canonical).hexdigest()
            if not isinstance(expected_hash, str) or not hmac.compare_digest(actual_hash, expected_hash):
                raise ValueError("L'intégrité du plan Oria n'a pas été confirmée par le Runtime.")
        files = plan.get("files")
        deletes = plan.get("delete_files")
        commands = plan.get("commands")
        if not isinstance(files, list) or len(files) > 12 or not isinstance(deletes, list) or len(deletes) > 8 or not isinstance(commands, list) or len(commands) > 4:
            raise ValueError("Le plan Oria dépasse les limites d'exécution locale.")
        written, deleted, command_results = [], [], []
        seen: set[str] = set()
        for entry in files:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Le verrou d'écriture du projet est perdu ; le plan a été interrompu.")
            if not isinstance(entry, dict) or set(entry) != {"path", "content"} or not isinstance(entry.get("content"), str):
                raise ValueError("Fichier de plan invalide.")
            relative = self._agent_plan_path(entry["path"])
            if relative in seen or len(entry["content"].encode("utf-8")) > 65_000:
                raise ValueError("Fichier du plan dupliqué ou trop volumineux.")
            seen.add(relative)
            result = self._write_file(workspace, {
                "path": relative,
                "content_base64": base64.b64encode(entry["content"].encode("utf-8")).decode("ascii"),
            })
            written.append({"path": relative, "size": result["size"]})
        for raw_path in deletes:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Le verrou d'écriture du projet est perdu ; le plan a été interrompu.")
            relative = self._agent_plan_path(raw_path)
            if relative in seen:
                raise ValueError("Le plan ne peut pas écrire et supprimer le même fichier.")
            seen.add(relative)
            result = self._delete_file(workspace, {"path": relative})
            deleted.append({"path": relative, "deleted": result["deleted"]})
        for item in commands:
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Le verrou d'écriture du projet est perdu ; le plan a été interrompu.")
            if not isinstance(item, dict) or set(item) != {"command", "args", "working_directory", "timeout_seconds"}:
                raise ValueError("Commande du plan invalide.")
            command = str(item.get("command") or "").lower()
            args = item.get("args") if isinstance(item.get("args"), list) else []
            normalized_args = [str(arg).strip().lower() for arg in args]
            if command == "git" and normalized_args and normalized_args[0] in {
                "push", "commit", "clone", "fetch", "pull", "checkout", "switch",
                "reset", "rebase", "merge", "tag", "clean", "branch",
            }:
                raise ValueError("Les opérations Git modifiant ou publiant le dépôt sont interdites.")
            if command in {"npm", "pnpm", "yarn"}:
                if not normalized_args or normalized_args[0] not in {"run", "test"}:
                    raise ValueError("Les installations et publications package sont interdites.")
                if normalized_args[0] == "run" and (len(normalized_args) < 2 or normalized_args[1] not in {"build", "lint", "typecheck", "check", "test"}):
                    raise ValueError("Ce script package n'est pas autorisé.")
            if command in {"pip", "uv", "composer"} and normalized_args and normalized_args[0] in {
                "install", "uninstall", "add", "remove", "sync", "publish",
            }:
                raise ValueError("Les installations et publications de dépendances sont désactivées.")
            command_payload = {
                "command": item.get("command"), "args": item.get("args"),
                "working_directory": item.get("working_directory"),
                "timeout_seconds": item.get("timeout_seconds"),
            }
            if cancel_event is None:
                result = self._run_process(workspace, command_payload)
            else:
                result = self._run_process(workspace, command_payload, cancel_event=cancel_event)
            command_results.append(result)
            if not result.get("ok"):
                return {
                    "ok": False, "operation": "workspace.apply_plan",
                    "summary": str(plan.get("summary") or "")[:1200],
                    "files_written": written, "files_deleted": deleted,
                    "commands": command_results, "stopped_after_command_failure": True,
                }
        return {
            "ok": True, "operation": "workspace.apply_plan",
            "summary": str(plan.get("summary") or "")[:1200],
            "files_written": written, "files_deleted": deleted,
            "commands": command_results,
        }

    def _run_process(self, workspace: Path, payload: dict[str, Any], cancel_event=None) -> dict[str, Any]:
        command = payload.get("command")
        args = payload.get("args", [])
        working_directory = str(payload.get("working_directory") or ".")
        timeout = int(payload.get("timeout_seconds") or 300)
        if not isinstance(command, str) or command.lower() not in _ALLOWED_EXECUTABLES:
            raise ValueError("Ce programme n'est pas autorisé par la politique locale Oria.")
        if not isinstance(args, list) or len(args) > 100 or any(not isinstance(x, str) or len(x) > 2000 for x in args):
            raise ValueError("Les arguments du processus sont invalides.")
        if any(str(x).strip().lower() in _BLOCKED_ARGS for x in args):
            raise ValueError("Un argument d'interpréteur système est interdit.")
        timeout = max(1, min(timeout, self.config.max_task_seconds))
        relative_cwd = "" if working_directory == "." else safe_relative_path(working_directory)
        cwd = workspace if not relative_cwd else workspace / Path(*PurePosixPath(relative_cwd).parts)
        cwd.mkdir(parents=True, exist_ok=True)
        _assert_inside(workspace, cwd)
        executable = shutil.which(command)
        if not executable:
            raise ValueError(f"Le programme requis ({command}) n'est pas disponible sur cet ordinateur.")
        process_command = self._build_process_command(executable, args)
        env = {key: os.environ[key] for key in (
            "PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "APPDATA",
            "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
        ) if key in os.environ}
        env["NO_COLOR"] = "1"
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
            process = subprocess.Popen(
                process_command, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                stdout=stdout_file, stderr=stderr_file, shell=False, creationflags=creationflags,
            )
            with self._active_lock:
                self._active_process = process
            started_at = time.monotonic()
            timed_out = False
            lease_lost = False
            try:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        lease_lost = True
                        self._terminate_process_tree(process)
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=3)
                        break

                    remaining = timeout - (time.monotonic() - started_at)
                    if remaining <= 0:
                        timed_out = True
                        self._terminate_process_tree(process)
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=3)
                        break

                    try:
                        process.wait(timeout=min(0.25, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                exit_code = process.returncode if process.returncode is not None else -9
            finally:
                with self._active_lock:
                    if self._active_process is process:
                        self._active_process = None
            stdout_file.seek(0, os.SEEK_END)
            stdout_size = stdout_file.tell()
            stdout_file.seek(max(0, stdout_size - self.config.max_output_bytes))
            stdout = stdout_file.read(self.config.max_output_bytes).decode("utf-8", errors="replace")
            stderr_file.seek(0, os.SEEK_END)
            stderr_size = stderr_file.tell()
            stderr_file.seek(max(0, stderr_size - self.config.max_output_bytes))
            stderr = stderr_file.read(self.config.max_output_bytes).decode("utf-8", errors="replace")
        return {
            "ok": exit_code == 0 and not timed_out and not lease_lost,
            "operation": "process.run",
            "exit_code": exit_code,
            "timed_out": timed_out,
            "lease_lost": lease_lost,
            "stdout": stdout,
            "stderr": stderr,
            "stdout_truncated": stdout_size > self.config.max_output_bytes,
            "stderr_truncated": stderr_size > self.config.max_output_bytes,
        }
