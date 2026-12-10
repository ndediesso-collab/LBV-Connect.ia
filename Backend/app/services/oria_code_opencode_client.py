"""Small server-side adapter for the OpenCode V2 HTTP API.

This module deliberately exposes filesystem and shell operations only. It does
not expose prompt, command, synthetic-message, generation, model, or agent
endpoints: Oria remains responsible for all reasoning and model calls.

IMPORTANT: application-level path validation is defence in depth, not a
sandbox. Do not enable filesystem writes or shell execution in a shared host
process until each workspace is protected by an OS/container boundary.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx


class OpenCodeAdapterError(RuntimeError):
    """Base error for the Oria -> OpenCode adapter."""


class OpenCodeNotConfiguredError(OpenCodeAdapterError):
    """The private OpenCode server is not configured safely."""


class OpenCodeRequestError(OpenCodeAdapterError):
    """OpenCode returned an unsuccessful or malformed response."""
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class UnsafeWorkspacePathError(OpenCodeAdapterError):
    """A path cannot be proven to remain inside the assigned workspace."""


class OpenCodeOperationDisabledError(OpenCodeAdapterError):
    """A high-risk OpenCode capability is disabled by default."""


@dataclass(frozen=True, slots=True)
class Workspace:
    user_id: str
    project_id: str
    directory: Path


_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-"
    r"[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$"
)
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,128}$")
_BLOCKED_SHELL_TOKENS = re.compile(
    r"(?i)(?:^|[;&|\s])(?:sudo|su|doas|docker|podman|nerdctl|mount|umount|"
    r"chroot|nsenter|unshare|systemctl|service)(?:\s|$)|"
    r"/var/run/docker\.sock|169\.254\.(?:169\.254|170\.2)"
)


def _as_uuid(value: str, label: str) -> str:
    candidate = str(value or "").strip()
    if not _UUID_RE.fullmatch(candidate):
        raise UnsafeWorkspacePathError(f"{label} doit être un UUID valide.")
    # Canonicalise casing and formatting without trusting caller-supplied paths.
    return str(UUID(candidate))


def safe_relative_path(value: str | None, *, allow_empty: bool = False) -> str:
    """Return a canonical POSIX relative path or reject traversal/absolute paths."""
    raw = "" if value is None else str(value)
    if "\x00" in raw:
        raise UnsafeWorkspacePathError("Le chemin contient un caractère interdit.")
    raw = raw.replace("\\", "/")
    if not raw and allow_empty:
        return ""
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise UnsafeWorkspacePathError("Un chemin relatif au projet est requis.")

    parts = raw.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise UnsafeWorkspacePathError("Le chemin relatif est invalide.")
    if any(part.endswith((".", " ")) for part in parts):
        raise UnsafeWorkspacePathError("Le chemin contient un segment invalide.")
    return str(PurePosixPath(*parts))


class OriaCodeWorkspaceResolver:
    """Build canonical workspaces from authenticated IDs, never browser paths."""

    def __init__(self, root: str | Path) -> None:
        configured_root = Path(root).expanduser()
        if not configured_root.is_absolute():
            raise OpenCodeNotConfiguredError(
                "ORIA_CODE_WORKSPACE_ROOT doit être un chemin absolu."
            )
        try:
            self.root = configured_root.resolve(strict=True)
        except OSError as exc:
            raise OpenCodeNotConfiguredError(
                "Le répertoire racine des workspaces Oria Code doit exister."
            ) from exc
        if not self.root.is_dir():
            raise OpenCodeNotConfiguredError(
                "ORIA_CODE_WORKSPACE_ROOT doit désigner un dossier."
            )

    def resolve(
        self,
        user_id: str,
        project_id: str,
        *,
        create: bool = False,
    ) -> Workspace:
        owner = _as_uuid(user_id, "user_id")
        project = _as_uuid(project_id, "project_id")
        candidate = self.root / owner / project

        if create:
            # Check each existing ancestor before making a directory. A symlink
            # below the configured root must never be followed during creation.
            owner_directory = self.root / owner
            if owner_directory.is_symlink():
                raise UnsafeWorkspacePathError(
                    "Le dossier utilisateur ne peut pas être un lien symbolique."
                )
            owner_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not owner_directory.resolve(strict=True).is_relative_to(self.root):
                raise UnsafeWorkspacePathError(
                    "Le dossier utilisateur sort du répertoire Oria Code autorisé."
                )
            if candidate.is_symlink():
                raise UnsafeWorkspacePathError(
                    "Le workspace projet ne peut pas être un lien symbolique."
                )
            candidate.mkdir(mode=0o700, parents=True, exist_ok=True)

        try:
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise UnsafeWorkspacePathError(
                "Le workspace du projet n'existe pas encore."
            ) from exc
        if not resolved.is_dir() or not resolved.is_relative_to(self.root):
            raise UnsafeWorkspacePathError(
                "Le workspace résolu sort du répertoire Oria Code autorisé."
            )
        return Workspace(owner, project, resolved)


def _assert_no_symlink_path(workspace: Path, relative_path: str) -> None:
    """Reject existing symlink components to reduce link-based path escapes.

    This check is intentionally not presented as an isolation boundary: a
    concurrent process can still race a filesystem check. The OS sandbox must
    enforce the final boundary.
    """
    current = workspace
    for segment in PurePosixPath(relative_path).parts:
        current = current / segment
        if current.is_symlink():
            raise UnsafeWorkspacePathError(
                "Les liens symboliques ne sont pas autorisés dans cette opération."
            )
        if current.exists():
            resolved = current.resolve(strict=True)
            if not resolved.is_relative_to(workspace):
                raise UnsafeWorkspacePathError(
                    "Le chemin résolu sort du workspace du projet."
                )


class OriaCodeOpenCodeClient:
    """HTTP client for the private OpenCode V2 server.

    Environment variables:
      ORIA_CODE_OPENCODE_URL: private server base URL (required)
      OPENCODE_PASSWORD: OpenCode V2 Basic Auth password (required)
      ORIA_CODE_WORKSPACE_ROOT: existing absolute root for assigned workspaces
      ORIA_CODE_OPENCODE_WRITE_ENABLED: explicit opt-in for experimental writes
      ORIA_CODE_OPENCODE_SHELL_ENABLED: explicit opt-in for shell execution

    The Basic Auth username is fixed by OpenCode V2 to ``opencode``.
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        password: str | None = None,
        workspace_root: str | Path | None = None,
        write_enabled: bool | None = None,
        shell_enabled: bool | None = None,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        raw_url = (base_url or os.getenv("ORIA_CODE_OPENCODE_URL") or "").strip()
        secret = password if password is not None else os.getenv("OPENCODE_PASSWORD", "")
        if not raw_url or not secret:
            raise OpenCodeNotConfiguredError(
                "Configurer ORIA_CODE_OPENCODE_URL et OPENCODE_PASSWORD côté serveur."
            )
        parsed = httpx.URL(raw_url)
        if parsed.scheme not in {"http", "https"} or not parsed.host:
            raise OpenCodeNotConfiguredError("L'URL OpenCode est invalide.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise OpenCodeNotConfiguredError(
                "L'URL OpenCode ne doit contenir ni identifiants, ni paramètres, ni fragment."
            )
        if parsed.path not in {"", "/"}:
            raise OpenCodeNotConfiguredError(
                "L'URL OpenCode doit désigner la racine du serveur."
            )

        root = workspace_root or os.getenv("ORIA_CODE_WORKSPACE_ROOT")
        if not root:
            raise OpenCodeNotConfiguredError(
                "Configurer ORIA_CODE_WORKSPACE_ROOT côté serveur."
            )
        self.workspaces = OriaCodeWorkspaceResolver(root)
        self.write_enabled = (
            write_enabled
            if write_enabled is not None
            else os.getenv("ORIA_CODE_OPENCODE_WRITE_ENABLED", "0") == "1"
        )
        self.shell_enabled = (
            shell_enabled
            if shell_enabled is not None
            else os.getenv("ORIA_CODE_OPENCODE_SHELL_ENABLED", "0") == "1"
        )
        self._http = httpx.Client(
            base_url=str(parsed).rstrip("/"),
            auth=httpx.BasicAuth("opencode", secret),
            timeout=httpx.Timeout(timeout_seconds, connect=5.0),
            follow_redirects=False,
            transport=transport,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "OriaCodeOpenCodeClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @staticmethod
    def _raise_for_response(response: httpx.Response) -> None:
        if response.is_error:
            # Do not echo upstream bodies: they may contain paths or secrets.
            raise OpenCodeRequestError(
                f"OpenCode a rÃ©pondu avec le statut HTTP {response.status_code}.",
                status_code=response.status_code,
            )
    @staticmethod
    def _unwrap_data(payload: Any) -> Any:
        """Unwrap the response envelope used by OpenCode V2.

        V2 JSON endpoints commonly return {"data": <result>}. Keep support
        for an unwrapped result as well, which makes the adapter tolerant of
        endpoints such as /api/info and older-compatible test transports.
        """
        if isinstance(payload, dict) and "data" in payload:
            return payload["data"]
        return payload

    def _workspace(
        self,
        user_id: str,
        project_id: str,
        *,
        create: bool = False,
    ) -> Workspace:
        return self.workspaces.resolve(user_id, project_id, create=create)

    @staticmethod
    def _location_params(workspace: Workspace, **extra: str) -> list[tuple[str, str]]:
        return [("location[directory]", str(workspace.directory)), *extra.items()]

    def health(self) -> dict[str, Any]:
        """Check the server API without starting or prompting an agent."""
        response = self._http.get("/api/info")
        self._raise_for_response(response)
        payload = response.json()
        if not isinstance(payload, dict):
            raise OpenCodeRequestError("Réponse de santé OpenCode invalide.")
        return payload

    def create_session(
        self,
        user_id: str,
        project_id: str,
        *,
        title: str = "Oria Code",
    ) -> dict[str, Any]:
        """Create an idle session at the server-assigned project directory.

        No prompt/model call is made. The session stays idle until Oria uses
        filesystem/shell endpoints; this adapter intentionally has no prompt API.
        """
        workspace = self._workspace(user_id, project_id, create=True)
        response = self._http.post(
            "/api/session",
            json={
                "title": str(title or "Oria Code")[:120],
                "location": {"directory": str(workspace.directory)},
            },
        )
        self._raise_for_response(response)
        payload = self._unwrap_data(response.json())
        if not isinstance(payload, dict) or not isinstance(payload.get("id"), str):
            raise OpenCodeRequestError(
                "OpenCode a créé la réponse, mais n'a pas retourné d'identifiant de session exploitable."
            )
        return payload

    def get_session(
        self,
        user_id: str,
        project_id: str,
        session_id: str,
    ) -> dict[str, Any]:
        """Retrieve an existing session only when it belongs to this workspace.

        This endpoint does not send a prompt, create a model call, or invoke the
        OpenCode agent. Session IDs are treated as opaque server references.
        """
        session = str(session_id or "").strip()
        if not _SESSION_ID_RE.fullmatch(session):
            raise UnsafeWorkspacePathError("Identifiant de session OpenCode invalide.")
        try:
            workspace = self._workspace(user_id, project_id)
        except UnsafeWorkspacePathError as exc:
            if str(exc) == "Le workspace du projet n'existe pas encore.":
                raise OpenCodeRequestError(
                    "Le workspace de cette session doit Ãªtre recrÃ©Ã©.", status_code=404
                ) from exc
            raise
        response = self._http.get(f"/api/session/{quote(session, safe='')}")
        self._raise_for_response(response)
        payload = self._unwrap_data(response.json())
        if not isinstance(payload, dict) or payload.get("id") != session:
            raise OpenCodeRequestError("La rÃ©ponse de session OpenCode est invalide.")
        location = payload.get("location") if isinstance(payload.get("location"), dict) else {}
        raw_directory = location.get("directory") or payload.get("directory")
        if not isinstance(raw_directory, str) or not raw_directory.strip():
            raise UnsafeWorkspacePathError("La session OpenCode ne possÃ¨de pas de workspace vÃ©rifiable.")
        try:
            actual = Path(raw_directory).expanduser().resolve(strict=False)
            expected = workspace.directory.resolve(strict=True)
        except OSError as exc:
            raise UnsafeWorkspacePathError("Le workspace de la session OpenCode est inaccessible.") from exc
        if os.path.normcase(str(actual)) != os.path.normcase(str(expected)):
            raise UnsafeWorkspacePathError("La session OpenCode est rattachÃ©e Ã  un autre projet.")
        return payload
    def list_files(
        self,
        user_id: str,
        project_id: str,
        *,
        relative_directory: str = "",
    ) -> list[dict[str, Any]]:
        """List only entries proven to be relative to the assigned workspace.

        OpenCode documents that fs.list can include parents and siblings outside
        the requested directory. Such entries are removed here; OS isolation is
        still required because a shared server API is not a tenant boundary.
        """
        workspace = self._workspace(user_id, project_id)
        relative = safe_relative_path(relative_directory, allow_empty=True)
        params = self._location_params(workspace)
        if relative:
            params.append(("path", relative))
        response = self._http.get("/api/fs/list", params=params)
        self._raise_for_response(response)
        payload = self._unwrap_data(response.json())
        entries = payload if isinstance(payload, list) else payload.get("entries") if isinstance(payload, dict) else None
        if not isinstance(entries, list):
            raise OpenCodeRequestError("La réponse d'arborescence OpenCode est invalide.")

        filtered: list[dict[str, Any]] = []
        prefix = PurePosixPath(relative) if relative else PurePosixPath()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            raw_entry_path = entry.get("path") or entry.get("name")
            if not isinstance(raw_entry_path, str):
                continue
            try:
                candidate = safe_relative_path(raw_entry_path)
            except UnsafeWorkspacePathError:
                continue
            candidate_path = PurePosixPath(candidate)
            if relative and candidate_path.parts[: len(prefix.parts)] != prefix.parts:
                candidate_path = prefix / candidate_path
            if not candidate_path.parts or candidate_path.is_absolute() or ".." in candidate_path.parts:
                continue
            entry_type = str(entry.get("type") or "").lower()
            if (entry.get("isSymlink") or entry.get("is_symlink")
                    or entry.get("symlink") or entry_type in {"symlink", "link"}):
                continue
            item = dict(entry)
            item["path"] = candidate_path.as_posix()
            filtered.append(item)
        return filtered

    def read_file(
        self,
        user_id: str,
        project_id: str,
        relative_path: str,
    ) -> bytes:
        workspace = self._workspace(user_id, project_id)
        relative = safe_relative_path(relative_path)
        _assert_no_symlink_path(workspace.directory, relative)
        encoded = quote(relative, safe="/")
        response = self._http.get(
            f"/api/fs/read/{encoded}",
            params=self._location_params(workspace),
        )
        self._raise_for_response(response)
        return response.content

    def write_file(
        self,
        user_id: str,
        project_id: str,
        relative_path: str,
        content: bytes | str,
    ) -> dict[str, Any]:
        """Write a file through OpenCode's experimental endpoint.

        Disabled unless explicitly enabled. The endpoint is documented as not
        confined to the requested location, so the path is validated twice and
        the host/container must independently confine filesystem access.
        """
        if not self.write_enabled:
            raise OpenCodeOperationDisabledError(
                "L'écriture OpenCode expérimentale est désactivée."
            )
        workspace = self._workspace(user_id, project_id)
        relative = safe_relative_path(relative_path)
        _assert_no_symlink_path(workspace.directory, relative)
        target = (workspace.directory / PurePosixPath(relative)).resolve(strict=False)
        if not target.is_relative_to(workspace.directory):
            raise UnsafeWorkspacePathError("La destination sort du workspace.")
        data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        response = self._http.post(
            "/api/experimental/fs/write",
            params=self._location_params(workspace, path=relative),
            content=data,
            headers={"Content-Type": "application/octet-stream"},
        )
        self._raise_for_response(response)
        payload = self._unwrap_data(response.json())
        if not isinstance(payload, dict):
            raise OpenCodeRequestError("La réponse d'écriture OpenCode est invalide.")
        return payload

    def run_shell(
        self,
        user_id: str,
        project_id: str,
        session_id: str,
        command: str,
    ) -> None:
        """Run one shell command in the session's workspace (no agent prompt)."""
        if not self.shell_enabled:
            raise OpenCodeOperationDisabledError(
                "L'exécution shell OpenCode est désactivée."
            )
        session = str(session_id or "").strip()
        if not _SESSION_ID_RE.fullmatch(session):
            raise UnsafeWorkspacePathError("Identifiant de session OpenCode invalide.")
        workspace = self._workspace(user_id, project_id)
        if not isinstance(command, str) or not command.strip() or len(command) > 20_000:
            raise UnsafeWorkspacePathError("La commande est vide ou trop longue.")
        if _BLOCKED_SHELL_TOKENS.search(command):
            raise UnsafeWorkspacePathError(
                "La commande contient une opération système interdite."
            )
        # OpenCode sessions are global to the server account. Resolve the
        # stored session and fail closed unless it points to this exact project
        # workspace. The API route must ALSO verify project ownership in SQL.
        session_response = self._http.get(
            f"/api/session/{quote(session, safe='')}"
        )
        self._raise_for_response(session_response)
        session_payload = self._unwrap_data(session_response.json())
        if not isinstance(session_payload, dict):
            raise OpenCodeRequestError("La session OpenCode est invalide.")
        location = session_payload.get("location")
        session_directory = (
            location.get("directory") if isinstance(location, dict)
            else session_payload.get("directory")
        )
        if not isinstance(session_directory, str):
            raise OpenCodeRequestError(
                "OpenCode n'a pas retourné le répertoire de la session ; opération refusée."
            )
        try:
            resolved_session_directory = Path(session_directory).resolve(strict=True)
        except OSError as exc:
            raise UnsafeWorkspacePathError(
                "Le répertoire de la session OpenCode est introuvable."
            ) from exc
        if resolved_session_directory != workspace.directory:
            raise UnsafeWorkspacePathError(
                "Cette session OpenCode n'appartient pas au projet demandé."
            )

        # The current API exposes a location-scoped shell endpoint rather
        # than a shell subresource on the session. Keep the session ownership
        # check above, then execute only in the server-derived workspace.
        response = self._http.post(
            "/api/shell",
            params=self._location_params(workspace),
            json={"command": command},
        )
        self._raise_for_response(response)
        if response.status_code not in {200, 202, 204}:
            raise OpenCodeRequestError("Réponse inattendue de l'exécution shell OpenCode.")
