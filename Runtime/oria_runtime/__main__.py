from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .app import OriaRuntime
from .config import RuntimeConfig
from .secure_store import SecretFile


def default_config_path() -> Path:
    base = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return base / "Oria" / "Runtime" / "runtime.json"


def main():
    parser = argparse.ArgumentParser(prog="oria-runtime", description="Oria Runtime local")
    parser.add_argument("command", choices=["enroll", "run", "status"])
    parser.add_argument("--config", default=str(default_config_path()))
    parser.add_argument("--enrollment-token")
    args = parser.parse_args()
    config = RuntimeConfig.load(args.config)
    runtime = OriaRuntime(config)
    try:
        if args.command == "enroll":
            if not args.enrollment_token:
                parser.error("--enrollment-token est obligatoire pour associer cet ordinateur.")
            device = runtime.enroll(args.enrollment_token)
            print(f"Oria Runtime associé : {device.get('device_name') or 'ordinateur'} ({device.get('id')}).")
        elif args.command == "status":
            print("Oria Runtime : appareil associé." if config.device_id else "Oria Runtime : association requise.")
        else:
            asyncio.run(runtime.run())
    finally:
        runtime.close()


if __name__ == "__main__":
    main()
