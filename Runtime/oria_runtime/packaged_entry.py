"""Windows package entry point for Oria Runtime.

This launcher deliberately keeps mutable state in %LOCALAPPDATA% and supports
both the packaged installer contract and the source-level CLI.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .app import OriaRuntime
from .config import RuntimeConfig

_LOGGER = logging.getLogger("oria_runtime.bootstrap")
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")


def _local_data_root() -> Path:
    local = os.getenv("LOCALAPPDATA")
    if not local:
        raise RuntimeError("Le dossier LOCALAPPDATA de cet utilisateur est introuvable.")
    return Path(local) / "Oria" / "Runtime"


def _payload_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _load_defaults() -> dict:
    candidates = (
        _payload_root() / "runtime-defaults.json",
        Path(__file__).resolve().parents[1] / "runtime-defaults.json",
    )
    for candidate in candidates:
        if candidate.is_file():
            value = json.loads(candidate.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                return value
    raise FileNotFoundError("Le fichier runtime-defaults.json est absent du package Oria.")


def _configure_logging() -> Path:
    log_dir = _local_data_root() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "runtime.log"
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=4,
            encoding="utf-8",
        )
    ]
    # Packaged builds may be created without a console subsystem.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=handlers,
        force=True,
    )
    return log_path


def _ensure_runtime_config(config_path: Path) -> None:
    if config_path.is_file():
        return
    defaults = _load_defaults()
    backend_url = str(defaults.get("backend_url") or "").strip().rstrip("/")
    if not backend_url.startswith("https://"):
        raise RuntimeError("L'URL HTTPS du Backend Oria est absente des paramètres du package.")
    data_dir = config_path.parent
    payload = {
        "backend_url": backend_url,
        "data_dir": str(data_dir),
        "workspace_root": str(data_dir / "Projects"),
        "device_name": str(defaults.get("device_name") or os.getenv("COMPUTERNAME") or "Windows PC")[:80],
        "runtime_version": str(defaults.get("runtime_version") or "0.3.0"),
        "engine_command": str(defaults.get("engine_command") or "opencode"),
        "engine_port": int(defaults.get("engine_port") or 4096),
        "inference_port": int(defaults.get("inference_port") or 4097),
        "heartbeat_seconds": int(defaults.get("heartbeat_seconds") or 20),
        "sync_interval_seconds": int(defaults.get("sync_interval_seconds") or 10),
        "max_task_seconds": int(defaults.get("max_task_seconds") or 1800),
        "max_output_bytes": int(defaults.get("max_output_bytes") or 65536),
    }
    config_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = config_path.with_suffix(config_path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        temporary.replace(config_path)
    except FileExistsError:
        temporary.unlink(missing_ok=True)


def _read_enrollment_token(token_file: Path) -> str:
    data_root = _local_data_root().resolve()
    candidate = token_file.expanduser().resolve()
    secrets_root = (data_root / "secrets").resolve()
    if candidate.parent != secrets_root:
        raise ValueError("Le fichier du code temporaire doit être dans le dossier sécurisé Oria.")
    if not candidate.is_file() or candidate.stat().st_size > 256:
        raise ValueError("Le fichier du code temporaire est absent ou invalide.")
    try:
        token = candidate.read_text(encoding="utf-8").strip()
    finally:
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            _LOGGER.warning("Le fichier temporaire d'association n'a pas pu être supprimé.")
    if not _TOKEN_RE.fullmatch(token):
        raise ValueError("Le code temporaire Oria est invalide ou expiré.")
    return token


def _prompt_enrollment_token() -> str | None:
    """Show a masked first-run enrollment prompt in the Store-installed app."""
    try:
        import tkinter as tk
        from tkinter import messagebox, simpledialog
    except Exception as exc:
        raise RuntimeError(
            "L'interface d'association Windows est indisponible dans ce package."
        ) from exc

    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showinfo(
            "Associer Oria Runtime",
            "Ouvre Oria Code > Mes ordinateurs, puis génère un code temporaire. "
            "Ce code est à usage unique et expire rapidement. Reviens ensuite ici.",
            parent=root,
        )
        token = simpledialog.askstring(
            "Association sécurisée",
            "Colle le code temporaire Oria :",
            show="*",
            parent=root,
        )
    finally:
        root.destroy()

    if token is None:
        return None
    token = token.strip()
    if not _TOKEN_RE.fullmatch(token):
        raise ValueError("Le code temporaire Oria est invalide ou expiré.")
    return token


def _engine_executable() -> Path:
    root = _payload_root()
    candidates = (
        root / "tools" / "engine" / "opencode.exe",
        root.parent / "tools" / "engine" / "opencode.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    found = shutil.which("opencode.exe") or shutil.which("opencode")
    if found:
        return Path(found).resolve()
    raise FileNotFoundError("Le moteur OpenCode intégré est introuvable dans Oria Runtime.")


def _self_test() -> None:
    for module in ("httpx", "websockets", "cryptography", "psutil", "tkinter"):
        importlib.import_module(module)
    defaults = _load_defaults()
    expected_version = str(defaults.get("opencode_version") or "").strip()
    engine = _engine_executable()
    completed = subprocess.run(
        [str(engine), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    version_text = (completed.stdout + "\n" + completed.stderr).strip()
    if completed.returncode != 0:
        raise RuntimeError("Le test du moteur OpenCode a échoué.")
    if expected_version and expected_version not in version_text:
        raise RuntimeError("La version du moteur OpenCode ne correspond pas au package.")
    log_path = _local_data_root() / "logs" / "self-test.txt"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "ORIA_RUNTIME_PAYLOAD_OK\n"
        f"OpenCode: {version_text}\n"
        f"Python embarqué: {sys.version.split()[0]}\n"
    )
    log_path.write_text(content, encoding="utf-8")
    if sys.stdout is not None:
        print(content, end="")


def _enroll(config_path: Path, token: str) -> None:
    runtime = OriaRuntime(RuntimeConfig.load(config_path))
    try:
        device = runtime.enroll(token)
        _LOGGER.info("Association locale Oria confirmée pour cet appareil.")
        print(f"Oria Runtime associé : {device.get('device_name') or 'ordinateur'}.")
    finally:
        runtime.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="OriaRuntime", description="Oria Runtime local")
    parser.add_argument("command", nargs="?", choices=("enroll", "run", "status"), default="run")
    parser.add_argument("--config", default=str(_local_data_root() / "runtime.json"))
    parser.add_argument("--enrollment-token")
    parser.add_argument("--enrollment-token-file")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    try:
        _configure_logging()
        if args.self_test:
            _self_test()
            return 0

        if args.enrollment_token and args.enrollment_token_file:
            parser.error("Utilise --enrollment-token ou --enrollment-token-file, pas les deux.")

        config_path = Path(args.config).expanduser()
        _ensure_runtime_config(config_path)

        token = args.enrollment_token
        if args.enrollment_token_file:
            token = _read_enrollment_token(Path(args.enrollment_token_file))

        if args.command == "status":
            config = RuntimeConfig.load(config_path)
            print(
                "Oria Runtime : appareil associé."
                if config.device_id
                else "Oria Runtime : association requise."
            )
            return 0

        config = RuntimeConfig.load(config_path)
        if not token and (args.command == "enroll" or not config.device_id):
            token = _prompt_enrollment_token()
            if token is None:
                _LOGGER.info("Association Oria annulée par l'utilisateur.")
                return 0

        if token:
            _enroll(config_path, token)
            if args.command == "enroll":
                return 0

        config = RuntimeConfig.load(config_path)
        if not config.device_id:
            raise RuntimeError("L'association de cet ordinateur n'a pas été confirmée par Oria.")
        runtime = OriaRuntime(config)
        try:
            asyncio.run(runtime.run())
        finally:
            runtime.close()
        return 0
    except KeyboardInterrupt:
        _LOGGER.info("Arrêt du Runtime demandé localement.")
        return 0
    except Exception:
        _LOGGER.exception("Oria Runtime a rencontré une erreur fatale.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
