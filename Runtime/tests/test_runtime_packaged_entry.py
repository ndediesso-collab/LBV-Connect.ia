from __future__ import annotations

import json
from pathlib import Path

import pytest

from oria_runtime import packaged_entry
from oria_runtime.config import RuntimeConfig


def test_package_bootstrap_creates_runtime_config_from_nonsecret_defaults(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "Oria" / "Runtime" / "runtime.json"

    packaged_entry._ensure_runtime_config(config_path)

    payload = json.loads(config_path.read_text(encoding="utf-8"))
    assert payload["backend_url"] == "https://lbv-connect-api.onrender.com"
    assert payload["data_dir"] == str(config_path.parent)
    assert payload["workspace_root"] == str(config_path.parent / "Projects")
    assert payload["runtime_version"] == "0.3.0"
    assert "device_id" not in payload


def test_package_bootstrap_does_not_overwrite_existing_runtime_identity(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "runtime.json"
    original = {
        "backend_url": "https://example.invalid",
        "device_id": "preserve-existing-device-id",
        "data_dir": str(tmp_path),
        "workspace_root": str(tmp_path / "Projects"),
    }
    config_path.write_text(json.dumps(original), encoding="utf-8")

    packaged_entry._ensure_runtime_config(config_path)

    assert json.loads(config_path.read_text(encoding="utf-8")) == original


def test_enrollment_token_file_is_read_once_and_removed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    secret_dir = tmp_path / "Oria" / "Runtime" / "secrets"
    secret_dir.mkdir(parents=True)
    token_file = secret_dir / "enrollment-test.txt"
    token = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-"
    token_file.write_text(token, encoding="utf-8")

    assert packaged_entry._read_enrollment_token(token_file) == token
    assert not token_file.exists()


def test_enrollment_token_file_must_be_inside_runtime_secrets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    outside_file = tmp_path / "not-an-enrollment-token.txt"
    outside_file.write_text("AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-", encoding="utf-8")

    with pytest.raises(ValueError, match="dossier sécurisé"):
        packaged_entry._read_enrollment_token(outside_file)

    assert outside_file.exists()


def test_runtime_config_expands_windows_localappdata_placeholder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    config_path = tmp_path / "runtime.json"
    config_path.write_text(
        json.dumps(
            {
                "backend_url": "https://example.invalid",
                "data_dir": "%LOCALAPPDATA%/Oria/Runtime",
                "workspace_root": "%LOCALAPPDATA%/Oria/Runtime/Projects",
            }
        ),
        encoding="utf-8",
    )

    config = RuntimeConfig.load(config_path)

    assert config.data_dir == (tmp_path / "Oria" / "Runtime").resolve()
    assert config.workspace_root == (tmp_path / "Oria" / "Runtime" / "Projects").resolve()
