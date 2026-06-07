import json
import sqlite3

from fastapi.testclient import TestClient

from app.main import app
from app.storage.db import DB_PATH, get_task, insert_task, update_task_status
from app.tasks.queue import celery_app


def _events(task_id: str) -> list[str]:
    with sqlite3.connect(str(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """
            SELECT event_type
            FROM task_events
            WHERE task_id = (SELECT id FROM tasks WHERE uuid = ?)
            ORDER BY id ASC
            """,
            (task_id,),
        )
        return [row["event_type"] for row in cur.fetchall()]


def _set_task_spec(task_id: str, spec: str) -> None:
    with sqlite3.connect(str(DB_PATH)) as conn:
        conn.execute("UPDATE tasks SET spec = ? WHERE uuid = ?", (spec, task_id))
        conn.commit()


def test_task_creation_and_event_logging(monkeypatch):
    monkeypatch.setattr("app.tasks.worker.time.sleep", lambda _: None)
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        response = client.post(
            "/tasks",
            json={"spec": {"steps": 1}, "project_id": 7, "user_id": 8},
        )
        assert response.status_code == 200
        task_id = response.json().get("task_id")
        assert isinstance(task_id, str)

        state_response = client.get(f"/tasks/{task_id}")
        assert state_response.status_code == 200
        task = state_response.json()["task"]
        assert task["status"] == "completed"
        assert json.loads(task["spec"]) == {"steps": 1}

        logs_response = client.get(f"/tasks/{task_id}/logs")
        assert logs_response.status_code == 200
        logs = logs_response.json()
        assert isinstance(logs.get("events"), list)
        event_types = {event.get("event_type") for event in logs.get("events", [])}
        assert "task_created" in event_types
        assert "task_started" in event_types
        assert "task_completed" in event_types
        created_event = next(
            event for event in logs["events"] if event.get("event_type") == "task_created"
        )
        assert json.loads(created_event.get("payload") or "{}").get("project_id") == 7


def test_resume_preserves_zero_steps(monkeypatch):
    monkeypatch.setattr("app.tasks.worker.time.sleep", lambda _: None)
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        response = client.post("/tasks", json={"spec": {"steps": 0}})
        task_id = response.json()["task_id"]

        resume_response = client.post(f"/tasks/{task_id}/resume")
        assert resume_response.status_code == 200

    assert _events(task_id).count("task_step") == 0
    assert get_task(task_id)["status"] == "completed"


def test_resume_positive_steps_uses_persisted_json(monkeypatch):
    monkeypatch.setattr("app.tasks.worker.time.sleep", lambda _: None)
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        response = client.post("/tasks", json={"spec": {"steps": 1}})
        task_id = response.json()["task_id"]

        resume_response = client.post(f"/tasks/{task_id}/resume")
        assert resume_response.status_code == 200

    assert _events(task_id).count("task_step") == 2
    assert get_task(task_id)["status"] == "completed"


def test_resume_invalid_persisted_spec_fails_controlled(monkeypatch):
    monkeypatch.setattr("app.tasks.worker.time.sleep", lambda _: None)
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        response = client.post("/tasks", json={"spec": {"steps": 0}})
        task_id = response.json()["task_id"]
        _set_task_spec(task_id, "{invalid")

        resume_response = client.post(f"/tasks/{task_id}/resume")
        assert resume_response.status_code == 500
        assert "stored task spec" in resume_response.json()["detail"]

    assert get_task(task_id)["status"] == "failed"


def test_non_eager_task_creation_remains_queued(monkeypatch):
    def fake_apply_async(*args, **kwargs):
        return None

    monkeypatch.setattr("app.main.run_task.apply_async", fake_apply_async)
    celery_app.conf.task_always_eager = False

    with TestClient(app) as client:
        response = client.post("/tasks", json={"spec": {"steps": 1}})
        task_id = response.json()["task_id"]

    assert get_task(task_id)["status"] == "queued"


def test_terminal_task_status_is_not_overwritten():
    task_id = "terminal-task"
    insert_task(task_id, 0, 0, "completed", json.dumps({"steps": 0}))

    changed = update_task_status(task_id, "queued")

    assert changed is False
    assert get_task(task_id)["status"] == "completed"


def test_cancel_missing_task_returns_not_found():
    with TestClient(app) as client:
        response = client.post("/tasks/missing-task/cancel")

    assert response.status_code == 404


def test_cancel_existing_queued_task(monkeypatch):
    revoked: list[tuple[str, bool]] = []

    def fake_revoke(task_id: str, terminate: bool = False):
        revoked.append((task_id, terminate))

    monkeypatch.setattr(celery_app.control, "revoke", fake_revoke)
    task_id = "queued-cancel-task"
    insert_task(task_id, 0, 0, "queued", json.dumps({"steps": 1}))

    with TestClient(app) as client:
        response = client.post(f"/tasks/{task_id}/cancel")

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert revoked == [(task_id, True)]
    assert get_task(task_id)["status"] == "cancelled"
