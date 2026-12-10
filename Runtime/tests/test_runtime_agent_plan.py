from pathlib import Path
from types import SimpleNamespace

import pytest

from oria_runtime.executor import TaskExecutor


@pytest.fixture
def executor(tmp_path):
    config = SimpleNamespace(workspace_root=tmp_path, max_task_seconds=900, max_output_bytes=4096)
    return TaskExecutor(config)


def test_apply_plan_writes_file_without_running_commands(executor, tmp_path):
    project = "123e4567-e89b-42d3-a456-426614174000"
    result = executor.execute(project, {
        "operation": "workspace.apply_plan",
        "plan": {
            "summary": "Create hello file",
            "files": [{"path": "src/hello.txt", "content": "Bonjour Oria"}],
            "delete_files": [], "commands": [], "notes": [],
        },
    })
    assert result["ok"] is True
    assert (tmp_path / project / "src" / "hello.txt").read_text(encoding="utf-8") == "Bonjour Oria"


def test_apply_plan_refuses_env_secret(executor):
    project = "123e4567-e89b-42d3-a456-426614174000"
    with pytest.raises(ValueError, match="secret"):
        executor.execute(project, {
            "operation": "workspace.apply_plan",
            "plan": {
                "summary": "bad", "files": [{"path": ".env", "content": "K=x"}],
                "delete_files": [], "commands": [], "notes": [],
            },
        })


def test_apply_plan_refuses_unsupported_command(executor):
    project = "123e4567-e89b-42d3-a456-426614174000"
    with pytest.raises(ValueError, match="pas autorisé"):
        executor.execute(project, {
            "operation": "workspace.apply_plan",
            "plan": {
                "summary": "bad", "files": [], "delete_files": [],
                "commands": [{"command": "powershell", "args": ["-Command", "whoami"], "working_directory": ".", "timeout_seconds": 10}],
                "notes": [],
            },
        })


def test_apply_plan_stops_after_failed_command(executor, monkeypatch):
    project = "123e4567-e89b-42d3-a456-426614174000"
    calls = []
    def fake_run(workspace, payload):
        calls.append(payload)
        return {"ok": False, "exit_code": 1, "stderr": "build failed"}
    monkeypatch.setattr(executor, "_run_process", fake_run)
    result = executor.execute(project, {
        "operation": "workspace.apply_plan",
        "plan": {
            "summary": "build", "files": [], "delete_files": [],
            "commands": [
                {"command": "npm", "args": ["run", "build"], "working_directory": ".", "timeout_seconds": 300},
                {"command": "npm", "args": ["test"], "working_directory": ".", "timeout_seconds": 300},
            ],
            "notes": [],
        },
    })
    assert result["ok"] is False
    assert result["stopped_after_command_failure"] is True
    assert len(calls) == 1



def test_agent_plan_rejects_hash_mismatch(executor):
    project = "123e4567-e89b-42d3-a456-426614174000"
    plan = {"summary": "No change", "files": [], "delete_files": [], "commands": [], "notes": []}
    with pytest.raises(ValueError, match="intégrité"):
        executor.execute(project, {"operation": "workspace.apply_plan", "plan": plan, "plan_sha256": "0" * 64})


def test_apply_plan_refuses_git_push(executor):
    project = "123e4567-e89b-42d3-a456-426614174000"
    with pytest.raises(ValueError, match="Git"):
        executor.execute(project, {
            "operation": "workspace.apply_plan",
            "plan": {
                "summary": "No remote changes", "files": [], "delete_files": [],
                "commands": [{"command": "git", "args": ["push", "origin", "main"], "working_directory": ".", "timeout_seconds": 30}],
                "notes": [],
            },
        })
