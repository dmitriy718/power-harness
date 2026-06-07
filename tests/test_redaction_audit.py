import json
import logging
import sqlite3

from fastapi.testclient import TestClient

from app.main import app
from app.security.redaction import redact
from app.storage.db import DB_PATH, add_tool_call, insert_task
from app.tools import registry


def _latest_tool_call(task_id: str) -> dict[str, str]:
    with sqlite3.connect(str(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """
            SELECT input, output
            FROM tool_calls
            WHERE task_id = (SELECT id FROM tasks WHERE uuid = ?)
            ORDER BY id DESC
            LIMIT 1
            """,
            (task_id,),
        )
        return dict(cur.fetchone())


def _latest_audit(tool: str) -> dict[str, str]:
    with sqlite3.connect(str(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM tool_audits WHERE tool = ? ORDER BY id DESC LIMIT 1",
            (tool,),
        )
        return dict(cur.fetchone())


def test_redaction_covers_common_secret_shapes():
    value = redact(
        {
            "Authorization": "Bearer sk-secret",
            "OPENAI_API_KEY": "sk-secret",
            "password": "pw",
            "nested": "api_key=abc123",
            "private": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----",
        }
    )

    encoded = json.dumps(value)
    assert "sk-secret" not in encoded
    assert "abc123" not in encoded
    assert "PRIVATE KEY" not in encoded


def test_redaction_covers_raw_credential_urls():
    value = redact(
        {
            "plain": "postgresql://user:supersecret@example.com/db",
            "encoded": "mysql://user:p%40ssw0rd@example.com/db",
        }
    )

    encoded = json.dumps(value)
    assert "supersecret" not in encoded
    assert "p%40ssw0rd" not in encoded
    assert "[REDACTED]" in encoded


def test_api_response_redacts_tool_output_secret():
    with TestClient(app) as client:
        response = client.post(
            "/tools/run",
            json={"name": "run_shell", "args": ["echo Bearer sk-secret"]},
        )

    assert response.status_code == 200
    body = response.text
    assert "sk-secret" not in body
    assert "[REDACTED]" in body


def test_logs_do_not_include_command_output_secret(caplog):
    caplog.set_level(logging.INFO)

    registry.run("run_shell", "echo Bearer sk-secret")

    assert "sk-secret" not in caplog.text


def test_tool_call_record_redacts_secrets():
    task_id = "redacted-tool-call"
    insert_task(task_id, 0, 0, "queued", json.dumps({"steps": 0}))

    add_tool_call(
        task_id,
        "run_shell",
        {"Authorization": "Bearer sk-secret"},
        {"stdout": "api_key=abc123"},
    )

    row = _latest_tool_call(task_id)
    assert "sk-secret" not in row["input"]
    assert "abc123" not in row["output"]


def test_blocked_and_allowed_tool_calls_write_redacted_audit_entries():
    try:
        registry.run("run_shell", "rm -rf /", approval=True)
    except PermissionError:
        pass
    blocked = _latest_audit("run_shell")
    assert blocked["status"] == "blocked"

    registry.run("run_shell", "echo Bearer sk-secret", dry_run=True)
    allowed = _latest_audit("run_shell")
    assert allowed["status"] == "success"
    assert "sk-secret" not in allowed["result_summary"]
    assert "sk-secret" not in allowed["args"]
