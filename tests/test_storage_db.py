import json
import sqlite3

import pytest

from app.storage.db import DB_PATH, _get_conn, add_tool_call, insert_task


def _tool_call(task_id: str) -> dict[str, str]:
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


def test_add_tool_call_serializes_dict_and_list():
    task_id = "tool-call-structured"
    insert_task(task_id, 0, 0, "queued", json.dumps({"steps": 0}))

    add_tool_call(task_id, "tool", {"b": 2, "a": [1]}, ["ok"])

    row = _tool_call(task_id)
    assert row["input"] == '{"a":[1],"b":2}'
    assert json.loads(row["output"]) == ["ok"]


def test_add_tool_call_serializes_scalar_values():
    task_id = "tool-call-scalar"
    insert_task(task_id, 0, 0, "queued", json.dumps({"steps": 0}))

    add_tool_call(task_id, "tool", 7, True)

    row = _tool_call(task_id)
    assert json.loads(row["input"]) == 7
    assert json.loads(row["output"]) is True


def test_add_tool_call_rejects_unserializable_values():
    task_id = "tool-call-unserializable"
    insert_task(task_id, 0, 0, "queued", json.dumps({"steps": 0}))

    with pytest.raises(TypeError, match="JSON serializable"):
        add_tool_call(task_id, "tool", object())


def test_sqlite_connections_use_busy_timeout_and_wal():
    conn = _get_conn()
    try:
        busy_timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()

    assert busy_timeout == 30000
    assert journal_mode.lower() == "wal"
