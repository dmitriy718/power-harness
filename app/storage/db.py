import json
import os
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from typing import Any

from ..security.redaction import redact

DB_PATH = Path(os.environ.get("DATABASE_URL", "sqlite:///./data/nova_agent.db").replace("sqlite://", ""))
DB_DIR = DB_PATH.parent

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT, meta TEXT);
CREATE TABLE IF NOT EXISTS projects (id INTEGER PRIMARY KEY, name TEXT, meta TEXT);
CREATE TABLE IF NOT EXISTS conversations (id INTEGER PRIMARY KEY, project_id INTEGER, title TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, conversation_id INTEGER, role TEXT, content TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS memories (id INTEGER PRIMARY KEY, project_id INTEGER, kind TEXT, content TEXT, score REAL, created_at TEXT, source TEXT, confidence REAL, archived INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, uuid TEXT, project_id INTEGER, user_id INTEGER, status TEXT, spec TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS task_events (id INTEGER PRIMARY KEY, task_id INTEGER, event_type TEXT, payload TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS tool_calls (id INTEGER PRIMARY KEY, task_id INTEGER, tool TEXT, input TEXT, output TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS tool_audits (id INTEGER PRIMARY KEY, created_at TEXT, project_id INTEGER, task_id TEXT, tool TEXT, approval INTEGER, decision TEXT, risk TEXT, reason TEXT, args TEXT, result_summary TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS support_tickets (
    id INTEGER PRIMARY KEY,
    ticket_key TEXT UNIQUE,
    task_uuid TEXT,
    project_id INTEGER,
    status TEXT,
    title TEXT,
    problem TEXT,
    solution TEXT,
    plan TEXT,
    resolution TEXT,
    created_at TEXT,
    updated_at TEXT,
    closed_at TEXT
);
CREATE TABLE IF NOT EXISTS github_action_incidents (
    id INTEGER PRIMARY KEY,
    repo TEXT,
    run_id INTEGER,
    run_url TEXT,
    workflow_name TEXT,
    branch TEXT,
    commit_sha TEXT,
    conclusion TEXT,
    status TEXT,
    remediation_task_uuid TEXT,
    first_seen_at TEXT,
    updated_at TEXT,
    UNIQUE(repo, run_id)
);
CREATE TABLE IF NOT EXISTS artifacts (id INTEGER PRIMARY KEY, task_id INTEGER, path TEXT, meta TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS file_index (id INTEGER PRIMARY KEY, project_id INTEGER, path TEXT, chunk TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS repo_summaries (id INTEGER PRIMARY KEY, project_id INTEGER, summary TEXT, created_at TEXT);
"""


def _configure_conn(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")


def init_db():
    DB_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    _configure_conn(conn)
    cur = conn.cursor()
    cur.executescript(SCHEMA)
    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()

# Ensure DB initialized on import (helps tests and first-run)
try:
    init_db()
except Exception:
    # Lifespan startup performs the hard failure path. Import-time initialization is
    # best-effort so modules remain importable during partial configuration.
    pass

def _get_conn():
    DB_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    _configure_conn(conn)
    return conn


TERMINAL_TASK_STATUSES = {"blocked", "cancelled", "completed", "failed", "succeeded"}


def _json_text(value: Any) -> str:
    try:
        return json.dumps(redact(value), sort_keys=True, separators=(",", ":"))
    except TypeError as exc:
        raise TypeError(f"value is not JSON serializable: {exc}") from exc


def insert_task(uuid: str, project_id: int, user_id: int, status: str, spec: str):
    conn = _get_conn()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    cur.execute(
        "INSERT INTO tasks (uuid, project_id, user_id, status, spec, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (uuid, project_id, user_id, status, spec, now, now),
    )
    conn.commit()
    tid = cur.lastrowid
    conn.close()
    return tid


def update_task_status(uuid: str, status: str, *, force: bool = False) -> bool:
    conn = _get_conn()
    cur = conn.cursor()
    if force:
        cur.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE uuid = ?",
            (status, datetime.now(timezone.utc).isoformat(), uuid),
        )
    else:
        terminal_statuses = sorted(TERMINAL_TASK_STATUSES)
        placeholders = ", ".join("?" for _ in terminal_statuses)
        cur.execute(
            f"""
            UPDATE tasks
            SET status = ?, updated_at = ?
            WHERE uuid = ?
              AND (status IS NULL OR status NOT IN ({placeholders}))
            """,
            (
                status,
                datetime.now(timezone.utc).isoformat(),
                uuid,
                *terminal_statuses,
            ),
        )
    conn.commit()
    changed = cur.rowcount > 0
    conn.close()
    return changed


def get_task(uuid: str):
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM tasks WHERE uuid = ?", (uuid,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def add_tool_call(task_uuid: str, tool: str, input_text: Any, output_text: Any = "") -> None:
    conn = _get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO tool_calls (task_id, tool, input, output, created_at) VALUES ((SELECT id FROM tasks WHERE uuid = ?), ?, ?, ?, ?)",
        (
            task_uuid,
            tool,
            _json_text(input_text),
            _json_text(output_text),
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    conn.close()


def add_task_event(task_uuid: str, event_type: str, payload: Any) -> None:
    conn = _get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO task_events (task_id, event_type, payload, created_at) VALUES ((SELECT id FROM tasks WHERE uuid = ?), ?, ?, ?)",
        (task_uuid, event_type, _json_text(payload), datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    conn.close()


def add_tool_audit(
    *,
    tool: str,
    approval: bool,
    decision: str,
    risk: str,
    reason: str,
    args: Any,
    result_summary: Any,
    status: str,
    project_id: int | None = None,
    task_id: str | None = None,
) -> None:
    conn = _get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO tool_audits (
            created_at, project_id, task_id, tool, approval, decision, risk,
            reason, args, result_summary, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            datetime.now(timezone.utc).isoformat(),
            project_id,
            task_id,
            tool,
            1 if approval else 0,
            decision,
            risk,
            reason,
            _json_text(args),
            _json_text(result_summary),
            status,
        ),
    )
    conn.commit()
    conn.close()


def create_support_ticket(
    *,
    ticket_key: str,
    task_uuid: str,
    project_id: int,
    title: str,
    problem: str,
    status: str = "open",
) -> dict[str, Any]:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    cur.execute(
        """
        INSERT INTO support_tickets (
            ticket_key, task_uuid, project_id, status, title, problem,
            solution, plan, resolution, created_at, updated_at, closed_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticket_key) DO UPDATE SET
            task_uuid = excluded.task_uuid,
            project_id = excluded.project_id,
            status = excluded.status,
            title = excluded.title,
            problem = excluded.problem,
            updated_at = excluded.updated_at
        """,
        (ticket_key, task_uuid, project_id, status, title, problem, "", "[]", "", now, now, None),
    )
    conn.commit()
    cur.execute("SELECT * FROM support_tickets WHERE ticket_key = ?", (ticket_key,))
    row = dict(cur.fetchone())
    conn.close()
    return row


def update_support_ticket(ticket_key: str, **fields: Any) -> dict[str, Any] | None:
    allowed = {"status", "title", "problem", "solution", "plan", "resolution"}
    updates = {key: value for key, value in fields.items() if key in allowed}
    if not updates:
        return get_support_ticket(ticket_key)

    now = datetime.now(timezone.utc).isoformat()
    updates["updated_at"] = now
    if updates.get("status") in {"closed", "resolved"}:
        updates["closed_at"] = now

    assignments = ", ".join(f"{key} = ?" for key in updates)
    values = [_json_text(value) if key == "plan" else str(value) for key, value in updates.items()]
    values.append(ticket_key)

    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(f"UPDATE support_tickets SET {assignments} WHERE ticket_key = ?", values)
    conn.commit()
    cur.execute("SELECT * FROM support_tickets WHERE ticket_key = ?", (ticket_key,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def close_support_ticket(ticket_key: str, resolution: str) -> dict[str, Any] | None:
    return update_support_ticket(ticket_key, status="closed", resolution=resolution)


def get_support_ticket(ticket_key: str) -> dict[str, Any] | None:
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM support_tickets WHERE ticket_key = ?", (ticket_key,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def list_support_tickets(
    *,
    project_id: int | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 200))
    filters: list[str] = []
    values: list[Any] = []
    if project_id is not None:
        filters.append("project_id = ?")
        values.append(project_id)
    if status:
        filters.append("status = ?")
        values.append(status)
    where = f"WHERE {' AND '.join(filters)}" if filters else ""
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        f"SELECT * FROM support_tickets {where} ORDER BY id DESC LIMIT ?",
        (*values, limit),
    )
    rows = [dict(row) for row in cur.fetchall()]
    conn.close()
    return rows


def claim_github_action_incident(
    *,
    repo: str,
    run_id: int,
    run_url: str,
    workflow_name: str,
    branch: str,
    commit_sha: str,
    conclusion: str,
) -> bool:
    conn = _get_conn()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()
    cur.execute(
        """
        INSERT OR IGNORE INTO github_action_incidents (
            repo, run_id, run_url, workflow_name, branch, commit_sha,
            conclusion, status, remediation_task_uuid, first_seen_at, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            repo,
            int(run_id),
            run_url,
            workflow_name,
            branch,
            commit_sha,
            conclusion,
            "claimed",
            "",
            now,
            now,
        ),
    )
    conn.commit()
    claimed = cur.rowcount > 0
    conn.close()
    return claimed


def mark_github_action_incident_enqueued(repo: str, run_id: int, task_uuid: str) -> None:
    conn = _get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        UPDATE github_action_incidents
        SET status = ?, remediation_task_uuid = ?, updated_at = ?
        WHERE repo = ? AND run_id = ?
        """,
        ("enqueued", task_uuid, datetime.now(timezone.utc).isoformat(), repo, int(run_id)),
    )
    conn.commit()
    conn.close()


def list_github_action_incidents(limit: int = 50) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 200))
    conn = _get_conn()
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT * FROM github_action_incidents ORDER BY id DESC LIMIT ?", (limit,))
    rows = [dict(row) for row in cur.fetchall()]
    conn.close()
    return rows
