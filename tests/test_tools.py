import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.storage.db import DB_PATH
from app.tools import registry
from app.tools.filesystem import write_file


def _latest_audit(tool: str) -> dict[str, str]:
    with sqlite3.connect(str(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM tool_audits WHERE tool = ? ORDER BY id DESC LIMIT 1",
            (tool,),
        )
        return dict(cur.fetchone())


def test_filesystem_write_dry_run_without_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))
    result = write_file("note.txt", "hello", dry_run=True)
    assert "DRY-RUN" in result
    assert not (tmp_path / "note.txt").exists()


def test_shell_tool_blocks_dangerous_command_even_with_approval():
    with pytest.raises(PermissionError):
        registry.run("run_shell", "rm -rf /", approval=True, dry_run=True)

    audit = _latest_audit("run_shell")
    assert audit["status"] == "blocked"
    assert "destructive" in audit["reason"]


def test_shell_tool_dry_run_allows_benign_command():
    result = registry.run("run_shell", "echo hello", dry_run=True)

    assert result["returncode"] == 0
    assert result["dry_run"] is True
    assert "DRY-RUN" in result["stdout"]


def test_shell_tool_real_execution_requires_approval():
    with pytest.raises(PermissionError):
        registry.run("run_shell", "echo hello", dry_run=False)


def test_shell_tool_real_execution_with_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))

    result = registry.run("run_shell", "echo hello", dry_run=False, approval=True)

    assert result["returncode"] == 0
    assert result["stdout"] == "hello\n"


def test_write_tool_real_execution_requires_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))

    with pytest.raises(PermissionError):
        registry.run("write_file", "note.txt", "hello", dry_run=False)


def test_write_tool_real_execution_with_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))

    result = registry.run(
        "write_file",
        "note.txt",
        "hello",
        dry_run=False,
        approval=True,
    )

    assert result == str((tmp_path / "note.txt").resolve())
    assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "hello"


def test_tools_run_api_approval_required(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))

    with TestClient(app) as client:
        response = client.post(
            "/tools/run",
            json={
                "name": "write_file",
                "args": ["note.txt", "hello"],
                "kwargs": {"dry_run": False},
            },
        )

    assert response.status_code == 403


def test_tools_run_api_approval_granted(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))

    with TestClient(app) as client:
        response = client.post(
            "/tools/run",
            json={
                "name": "write_file",
                "args": ["note.txt", "hello"],
                "kwargs": {"dry_run": False},
                "approval": True,
                "project_id": 123,
            },
        )

    assert response.status_code == 200
    assert (tmp_path / "note.txt").read_text(encoding="utf-8") == "hello"
    audit = _latest_audit("write_file")
    assert audit["project_id"] == 123
    assert audit["approval"] == 1
    assert audit["status"] == "success"


def test_tools_run_api_unknown_tool():
    with TestClient(app) as client:
        response = client.post("/tools/run", json={"name": "missing_tool"})

    assert response.status_code == 404


def test_tools_run_api_malformed_args_returns_422():
    with TestClient(app) as client:
        response = client.post(
            "/tools/run",
            json={"name": "list_files", "args": {"path": "."}},
        )

    assert response.status_code == 422


def test_tools_run_api_rejects_extra_high_risk_kwargs():
    with TestClient(app) as client:
        response = client.post(
            "/tools/run",
            json={
                "name": "run_shell",
                "args": ["echo hello"],
                "kwargs": {"shell": True},
            },
        )

    assert response.status_code == 422


def test_tools_run_api_blocks_shell_command():
    with TestClient(app) as client:
        response = client.post(
            "/tools/run",
            json={
                "name": "run_shell",
                "args": ["powershell -EncodedCommand SQBFAFgA"],
                "approval": True,
            },
        )

    assert response.status_code == 403
    audit = _latest_audit("run_shell")
    assert audit["status"] == "blocked"
    assert json.loads(audit["args"])["args"][0].startswith("powershell")
