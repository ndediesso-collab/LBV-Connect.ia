from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _expanded_path(value: str | Path) -> Path:
    """Expand user and environment placeholders in Windows package paths."""
    raw = os.path.expanduser(str(value))
    raw = os.path.expandvars(raw)
    if os.name != "nt":
        raw = re.sub(
            r"%([^%]+)%",
            lambda match: os.getenv(match.group(1), match.group(0)),
            raw,
        )
    return Path(raw).resolve()


@dataclass(frozen=True)
class RuntimeConfig:
    backend_url: str
    data_dir: Path
    workspace_root: Path
    device_id: str | None = None
    device_name: str = "Windows PC"
    runtime_version: str = "0.1.0"
    engine_command: str = "opencode"
    engine_port: int = 4096
    heartbeat_seconds: int = 20
    sync_interval_seconds: int = 10
    max_task_seconds: int = 1800
    max_output_bytes: int = 65536
    inference_port: int = 4097

    @classmethod
    def load(cls, path: str | Path) -> "RuntimeConfig":
        config_path = _expanded_path(path)
        if not config_path.is_file():
            raise FileNotFoundError(f"Configuration Oria introuvable : {config_path}")
        raw: Any = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("La configuration Oria doit être un objet JSON.")
        backend_url = str(raw.get("backend_url") or os.getenv("ORIA_BACKEND_URL") or "").strip().rstrip("/")
        if not backend_url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
            raise ValueError("Renseigne l'URL HTTPS du backend Oria dans runtime.json.")
        data_dir = _expanded_path(raw.get("data_dir") or config_path.parent)
        workspace_root = _expanded_path(raw.get("workspace_root") or (data_dir / "Projects"))
        port = int(raw.get("engine_port", 4096))
        inference_port = int(raw.get("inference_port", 4097))
        if (
            not 1024 <= port <= 65535
            or not 1024 <= inference_port <= 65535
            or port == inference_port
        ):
            raise ValueError("Les ports locaux configurés sont invalides.")
        return cls(
            backend_url=backend_url,
            data_dir=data_dir,
            workspace_root=workspace_root,
            device_id=str(raw["device_id"]) if raw.get("device_id") else None,
            device_name=str(raw.get("device_name") or os.getenv("COMPUTERNAME") or "Windows PC")[:80],
            runtime_version=str(raw.get("runtime_version") or "0.1.0"),
            engine_command=str(raw.get("engine_command") or "opencode"),
            engine_port=port,
            inference_port=inference_port,
            heartbeat_seconds=max(10, min(int(raw.get("heartbeat_seconds", 20)), 60)),
            sync_interval_seconds=max(5, min(int(raw.get("sync_interval_seconds", 10)), 300)),
            max_task_seconds=max(10, min(int(raw.get("max_task_seconds", 1800)), 1800)),
            max_output_bytes=max(4096, min(int(raw.get("max_output_bytes", 65536)), 262144)),
        )


def write_default_config(path: str | Path, *, backend_url: str, data_dir: str | Path) -> Path:
    target = Path(path)
    root = Path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    workspace = root / "Projects"
    workspace.mkdir(parents=True, exist_ok=True)
    payload = {
        "backend_url": backend_url.rstrip("/"),
        "data_dir": str(root),
        "workspace_root": str(workspace),
        "device_name": os.getenv("COMPUTERNAME") or "Windows PC",
        "runtime_version": "0.1.0",
        "engine_command": "opencode",
        "engine_port": 4096,
        "inference_port": 4097,
        "heartbeat_seconds": 20,
        "sync_interval_seconds": 10,
        "max_task_seconds": 1800,
        "max_output_bytes": 65536,
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target
