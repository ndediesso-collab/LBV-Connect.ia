from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlsplit

import httpx


class OpenCodeError(RuntimeError):
    pass


class OpenCodeInterrupted(OpenCodeError):
    pass


class OpenCodeClient:
    """Authenticated client for the user's local OpenCode V2 HTTP API."""

    def __init__(
        self,
        base_url: str,
        password: str,
        *,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self._http = httpx.Client(
            base_url=self.base_url,
            auth=("opencode", password),
            timeout=httpx.Timeout(timeout_seconds, connect=5.0),
            follow_redirects=False,
            transport=transport,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._http.close()

    def _request(self, method: str, path: str, *, directory: Path | None = None,
                 json_body: dict[str, Any] | None = None, timeout: float | None = None):
        parsed_path = urlsplit(path)
        params = dict(parse_qsl(parsed_path.query, keep_blank_values=True))
        if directory:
            params["directory"] = str(directory.resolve())
        request_path = parsed_path.path
        request_kwargs = {
            "params": params or None,
            "timeout": timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
        }
        if json_body is not None:
            request_kwargs["json"] = json_body
        try:
            response = self._http.request(method, request_path, **request_kwargs)
        except httpx.TimeoutException:
            raise
        except httpx.HTTPError as exc:
            raise OpenCodeError("Le serveur OpenCode local est inaccessible.") from exc
        if response.is_error:
            raise OpenCodeError(f"OpenCode a refusé la requête ({response.status_code}).")
        return response

    def ensure_ready(self) -> dict[str, Any]:
        data = self._request("GET", "/api/info").json()
        if not isinstance(data, dict):
            raise OpenCodeError("Réponse de santé OpenCode invalide.")
        return data

    @staticmethod
    def _configure_workspace(workspace: Path, profile: dict[str, Any],
                             gateway_url: str, gateway_key: str) -> str:
        """Merge only Oria-owned config keys and never overwrite user config wholesale."""
        opencode_dir = workspace / ".opencode"
        agents_dir = opencode_dir / "agents"
        agents_dir.mkdir(parents=True, exist_ok=True)
        config_path = opencode_dir / "opencode.json"
        current: dict[str, Any] = {}
        if config_path.exists():
            try:
                loaded = json.loads(config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise OpenCodeError(
                    "Le fichier .opencode/opencode.json existant n'est pas du JSON valide. "
                    "Oria refuse de l'écraser."
                ) from exc
            if not isinstance(loaded, dict):
                raise OpenCodeError("La configuration OpenCode du projet doit être un objet JSON.")
            current = loaded

        providers = current.setdefault("providers", {})
        if not isinstance(providers, dict):
            raise OpenCodeError("La section providers de la configuration OpenCode est invalide.")
        providers["oria"] = {
            "name": "Oria Secure Gateway",
            "env": ["ORIA_CODE_GATEWAY_API_KEY"],
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {
                "baseURL": gateway_url.rstrip("/"),
                "timeout": 1200000,
                "chunkTimeout": 120000,
            },
            "models": {
                "agent": {
                    "name": "Oria Agent",
                    "modelID": "oria-agent",
                    "limit": {"context": 128000, "output": 8192},
                    "capabilities": {
                        "tools": True,
                        "input": ["text"],
                        "output": ["text"],
                    },
                },
            },
        }
        current["$schema"] = "https://opencode.ai/config.json"
        current["model"] = "oria/agent"
        current["default_agent"] = str(profile.get("id") or "oria-developer")
        agents = current.setdefault("agents", {})
        if not isinstance(agents, dict):
            raise OpenCodeError("La section agents de la configuration OpenCode est invalide.")
        profile_id = str(profile.get("id") or "")
        if not re.fullmatch(r"oria-[a-z0-9-]{2,48}", profile_id):
            raise OpenCodeError("Identifiant d'agent Oria invalide.")
        agent_permissions = (
            [
                {"action": "*", "resource": "*", "effect": "deny"},
                {"action": "read", "resource": "*", "effect": "allow"},
                {"action": "glob", "resource": "*", "effect": "allow"},
                {"action": "grep", "resource": "*", "effect": "allow"},
                {"action": "read", "resource": "**/.env*", "effect": "deny"},
                {"action": "read", "resource": "**/*credentials*", "effect": "deny"},
                {"action": "read", "resource": "**/*private*key*", "effect": "deny"},
                {"action": "external_directory", "resource": "*", "effect": "deny"},
            ] if profile_id == "oria-reviewer" else [
                {"action": "read", "resource": "*", "effect": "allow"},
                {"action": "glob", "resource": "*", "effect": "allow"},
                {"action": "grep", "resource": "*", "effect": "allow"},
                {"action": "edit", "resource": "*", "effect": "allow"},
                {"action": "shell", "resource": "*", "effect": "deny"},
                {"action": "shell", "resource": "npm install", "effect": "allow"},
                {"action": "shell", "resource": "npm install *", "effect": "allow"},
                {"action": "shell", "resource": "npm ci", "effect": "allow"},
                {"action": "shell", "resource": "npm run *", "effect": "allow"},
                {"action": "shell", "resource": "pnpm install", "effect": "allow"},
                {"action": "shell", "resource": "pnpm install *", "effect": "allow"},
                {"action": "shell", "resource": "pnpm run *", "effect": "allow"},
                {"action": "shell", "resource": "yarn install", "effect": "allow"},
                {"action": "shell", "resource": "yarn install *", "effect": "allow"},
                {"action": "shell", "resource": "yarn run *", "effect": "allow"},
                {"action": "shell", "resource": "pytest *", "effect": "allow"},
                {"action": "shell", "resource": "python -m pytest *", "effect": "allow"},
                {"action": "shell", "resource": "py -m pytest *", "effect": "allow"},
                {"action": "shell", "resource": "python -m compileall *", "effect": "allow"},
                {"action": "shell", "resource": "python -m pip install *", "effect": "allow"},
                {"action": "shell", "resource": "dotnet test *", "effect": "allow"},
                {"action": "shell", "resource": "cargo test *", "effect": "allow"},
                {"action": "shell", "resource": "go test *", "effect": "allow"},
                {"action": "shell", "resource": "git status", "effect": "allow"},
                {"action": "shell", "resource": "git status *", "effect": "allow"},
                {"action": "shell", "resource": "git diff", "effect": "allow"},
                {"action": "shell", "resource": "git diff *", "effect": "allow"},
                {"action": "shell", "resource": "git log *", "effect": "allow"},
                {"action": "shell", "resource": "git branch --show-current", "effect": "allow"},
                {"action": "shell", "resource": "git rev-parse *", "effect": "allow"},
                {"action": "read", "resource": "**/.env*", "effect": "deny"},
                {"action": "read", "resource": "**/*credentials*", "effect": "deny"},
                {"action": "read", "resource": "**/*private*key*", "effect": "deny"},
                {"action": "external_directory", "resource": "*", "effect": "deny"},
                {"action": "webfetch", "resource": "*", "effect": "deny"},
                {"action": "websearch", "resource": "*", "effect": "deny"},
            ]
        )
        agents[profile_id] = {
            "description": str(profile.get("description") or "Agent de développement Oria")[:240],
            "mode": "primary",
            "model": "oria/agent",
            "system": str(profile.get("system_prompt") or "")[:16000],
            "steps": 80,
            "permissions": agent_permissions,
        }
        temporary = config_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(config_path)
        return profile_id

    def ensure_session(self, project_id: str, workspace: Path,
                       profile: dict[str, Any], gateway_url: str,
                       gateway_key: str, session_id: str | None = None) -> str:
        profile_id = self._configure_workspace(workspace, profile, gateway_url, gateway_key)
        if session_id:
            try:
                self._request("GET", f"/api/session/{quote(session_id, safe='')}", directory=workspace)
                self._request(
                    "POST", f"/api/session/{quote(session_id, safe='')}/agent",
                    directory=workspace, json_body={"agent": profile_id},
                )
                self._request(
                    "POST", f"/api/session/{quote(session_id, safe='')}/model",
                    directory=workspace,
                    json_body={"model": {"providerID": "oria", "id": "agent"}},
                )
                return session_id
            except OpenCodeError:
                # A removed or incompatible persisted session is replaced below.
                pass

        created = self._request(
            "POST", "/api/session",
            json_body={
                "title": f"Oria Code · {workspace.name}",
                "agent": profile_id,
                "model": {"providerID": "oria", "id": "agent"},
                "location": {"directory": str(workspace.resolve())},
            },
        ).json()
        session_data = (
            created.get("data")
            if isinstance(created, dict) and isinstance(created.get("data"), dict)
            else created
        )
        if not isinstance(session_data, dict) or not session_data.get("id"):
            raise OpenCodeError("OpenCode n'a pas confirmé la création de la session.")
        return str(session_data["id"])

    def submit_and_wait(self, session_id: str, workspace: Path, prompt: str,
                        task_id: str, timeout_seconds: int,
                        cancel_event=None) -> dict[str, Any]:
        if cancel_event is not None and cancel_event.is_set():
            raise OpenCodeInterrupted("La tâche OpenCode a été interrompue avant l'envoi.")
        self._request(
            "POST", f"/api/session/{quote(session_id, safe='')}/prompt",
            directory=workspace,
            json_body={"id": task_id, "text": prompt, "resume": True,
                       "metadata": {"oria_task_id": task_id}},
        )
        if cancel_event is not None and cancel_event.is_set():
            self.interrupt(session_id, workspace)
            raise OpenCodeInterrupted("La tâche OpenCode a été interrompue.")
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                raise OpenCodeInterrupted("La tâche OpenCode a été interrompue.")
            remaining = max(1.0, min(10.0, deadline - time.monotonic()))
            try:
                self._request(
                    "POST", f"/api/experimental/session/{quote(session_id, safe='')}/wait",
                    directory=workspace, timeout=remaining + 2.0,
                )
                break
            except httpx.TimeoutException:
                continue
            except OpenCodeError as exc:
                if cancel_event is not None and cancel_event.is_set():
                    raise OpenCodeInterrupted("La tâche OpenCode a été interrompue.") from exc
                raise
        else:
            self.interrupt(session_id, workspace)
            raise OpenCodeError("La mission OpenCode a dépassé la durée maximale autorisée.")

        if cancel_event is not None and cancel_event.is_set():
            raise OpenCodeInterrupted("La tâche OpenCode a été interrompue.")

        result = self._request(
            "GET", f"/api/session/{quote(session_id, safe='')}/message",
            directory=workspace, timeout=30.0,
        ).json()
        messages = result if isinstance(result, list) else (
            result.get("data", []) if isinstance(result, dict) else []
        )
        for message in reversed(messages):
            if not isinstance(message, dict):
                continue
            info = message.get("info") if isinstance(message.get("info"), dict) else message
            if info.get("role") != "assistant":
                continue
            parts = message.get("parts") if isinstance(message.get("parts"), list) else []
            text_parts = [str(part.get("text") or "") for part in parts
                          if isinstance(part, dict) and part.get("type") == "text"]
            return {
                "ok": True,
                "summary": ("\n".join(text_parts).strip() or "Mission exécutée par OpenCode.")[:4000],
                "session_id": session_id,
            }
        return {"ok": True, "summary": "OpenCode a terminé la mission.", "session_id": session_id}

    def interrupt(self, session_id: str, workspace: Path) -> bool:
        try:
            result = self._request(
                "POST", f"/api/session/{quote(session_id, safe='')}/interrupt?resume=false",
                directory=workspace, timeout=10.0,
            ).json()
            data = result.get("data") if isinstance(result, dict) else None
            payload = data if isinstance(data, dict) else result
            return bool(payload.get("interrupted")) if isinstance(payload, dict) else False
        except OpenCodeError:
            return False
