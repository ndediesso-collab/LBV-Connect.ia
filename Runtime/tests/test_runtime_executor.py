from pathlib import Path

import pytest

from oria_runtime.config import RuntimeConfig
from oria_runtime.executor import TaskExecutor, safe_relative_path

PROJECT_ID = "11111111-1111-4111-8111-111111111111"


def config(tmp_path: Path):
    data = tmp_path / "data"
    return RuntimeConfig(
        backend_url="https://backend.example.test",
        data_dir=data,
        workspace_root=data / "Projects",
    )


def test_workspace_write_and_delete_are_relative(tmp_path):
    executor = TaskExecutor(config(tmp_path))
    result = executor.execute(PROJECT_ID, {
        "operation": "workspace.write_file", "path": "src/main.py", "content_base64": "cHJpbnQoMSk="
    })
    target = config(tmp_path).workspace_root / PROJECT_ID / "src" / "main.py"
    assert result["ok"] is True
    assert target.read_text() == "print(1)"
    deleted = executor.execute(PROJECT_ID, {"operation": "workspace.delete_file", "path": "src/main.py"})
    assert deleted["deleted"] is True
    assert not target.exists()


def test_path_traversal_is_rejected():
    with pytest.raises(ValueError):
        safe_relative_path("../other-project/secret.txt")


def test_process_run_uses_argv_without_shell(tmp_path):
    executor = TaskExecutor(config(tmp_path))
    result = executor.execute(PROJECT_ID, {"operation": "process.run", "command": "python", "args": ["--version"]})
    assert result["exit_code"] == 0
    assert "Python" in result["stdout"] or result["stderr"] == ""


def test_windows_command_shims_are_wrapped_without_shell_mode():
    from oria_runtime.executor import TaskExecutor

    command = TaskExecutor._build_process_command(
        r"C:\Tools\npm.cmd", ["test", "--runInBand"], windows=True
    )
    assert command[0].casefold() == r"C:\Windows\System32\cmd.exe".casefold()
    assert command[1:] == ["/d", "/c", r"C:\Tools\npm.cmd", "test", "--runInBand"]


def test_windows_command_shims_reject_shell_metacharacters():
    import pytest
    from oria_runtime.executor import TaskExecutor

    with pytest.raises(ValueError):
        TaskExecutor._build_process_command(r"C:\Tools\npm.cmd", ["test&whoami"], windows=True)


def test_process_run_terminates_when_project_lease_is_lost(tmp_path):
    import threading
    import time

    executor = TaskExecutor(config(tmp_path))
    lost = threading.Event()
    timer = threading.Timer(0.4, lost.set)
    timer.start()
    try:
        result = executor.execute(PROJECT_ID, {
            "operation": "process.run",
            "command": "python",
            "args": ["-c", "import time; time.sleep(10)"],
            "timeout_seconds": 15,
        }, cancel_event=lost)
    finally:
        timer.cancel()
    assert result["lease_lost"] is True
    assert result["ok"] is False
