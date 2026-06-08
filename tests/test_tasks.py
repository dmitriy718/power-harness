import json
import sqlite3
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import app
from app.storage.db import (
    DB_PATH,
    get_support_ticket,
    get_task,
    insert_task,
    list_github_action_incidents,
    update_task_status,
)
from app.tasks.queue import celery_app
from app.tasks.worker import _normalize_worker_command, monitor_github_actions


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


def test_problem_remediation_creates_ticket_and_dry_runs_verification(monkeypatch):
    monkeypatch.setattr("app.tasks.worker._agent_analysis", lambda *args, **kwargs: "2 + 2 = 4")
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        response = client.post(
            "/tasks",
            json={
                "project_id": 123,
                "user_id": 456,
                "spec": {
                    "type": "nova_problem_remediation",
                    "problem": "Demo question: what is 2+2?",
                    "repo": "owner/repo",
                    "branch": "main",
                    "verification_commands": ["python --version"],
                },
            },
        )
        assert response.status_code == 200
        task_id = response.json()["task_id"]

        logs = client.get(f"/tasks/{task_id}/logs").json()["events"]

    event_types = [event["event_type"] for event in logs]
    assert "support_ticket_opened" in event_types
    assert "solution_suggested" in event_types
    assert "verification_completed" in event_types
    assert "support_ticket_closed" in event_types

    ticket_key = f"nova-{task_id[:8]}"
    ticket = get_support_ticket(ticket_key)
    assert ticket is not None
    assert ticket["project_id"] == 123
    assert ticket["status"] == "closed"
    assert ticket["solution"] == "2 + 2 = 4"


def test_support_ticket_api_returns_remediation_ticket(monkeypatch):
    monkeypatch.setattr("app.tasks.worker._agent_analysis", lambda *args, **kwargs: "analysis")
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        create_response = client.post(
            "/tasks",
            json={
                "project_id": 77,
                "spec": {
                    "type": "nova_problem_remediation",
                    "problem": "ticket api smoke",
                    "verification_commands": ["python --version"],
                },
            },
        )
        task_id = create_response.json()["task_id"]
        ticket_key = f"nova-{task_id[:8]}"

        get_response = client.get(f"/support-tickets/{ticket_key}")
        list_response = client.get("/support-tickets", params={"project_id": 77})

    assert get_response.status_code == 200
    assert get_response.json()["ticket"]["ticket_key"] == ticket_key
    assert list_response.status_code == 200
    assert any(ticket["ticket_key"] == ticket_key for ticket in list_response.json()["tickets"])


def test_problem_remediation_runs_live_when_production_config_is_enabled(monkeypatch):
    monkeypatch.setattr("app.tasks.worker._agent_analysis", lambda *args, **kwargs: "analysis")
    monkeypatch.setattr(
        "app.tasks.worker.settings",
        SimpleNamespace(
            remediation_execute=True,
            remediation_push_to_github=False,
            remediation_command_timeout=120,
            remediation_default_cwd=".",
            model_auto_repair_enabled=False,
            repair_command="",
        ),
    )
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        response = client.post(
            "/tasks",
            json={
                "spec": {
                    "type": "nova_problem_remediation",
                    "problem": "production execution smoke",
                    "verification_commands": ["python --version"],
                },
            },
        )
        task_id = response.json()["task_id"]
        events = client.get(f"/tasks/{task_id}/logs").json()["events"]

    verification_payloads = [
        json.loads(event["payload"])
        for event in events
        if event["event_type"] == "verification_command_completed"
    ]
    assert verification_payloads
    assert verification_payloads[-1]["dry_run"] is False
    assert get_task(task_id)["status"] == "completed"


def test_problem_remediation_blocks_when_required_implementation_is_missing(monkeypatch):
    monkeypatch.setattr("app.tasks.worker._agent_analysis", lambda *args, **kwargs: "analysis")
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        response = client.post(
            "/tasks",
            json={
                "spec": {
                    "type": "nova_problem_remediation",
                    "problem": "must change code",
                    "requires_implementation": True,
                },
            },
        )
        task_id = response.json()["task_id"]

    ticket_key = f"nova-{task_id[:8]}"
    ticket = get_support_ticket(ticket_key)
    assert ticket is not None
    assert ticket["status"] == "needs_implementation"
    assert get_task(task_id)["status"] == "blocked"


def test_problem_remediation_uses_model_auto_repair(monkeypatch):
    repair_calls: list[dict] = []

    def fake_auto_repair(*args, **kwargs):
        repair_calls.append(kwargs)
        return {"status": "applied", "applied": 1}

    monkeypatch.setattr("app.tasks.worker._agent_analysis", lambda *args, **kwargs: "analysis")
    monkeypatch.setattr("app.tasks.worker._run_model_auto_repair", fake_auto_repair)
    monkeypatch.setattr(
        "app.tasks.worker.settings",
        SimpleNamespace(
            remediation_execute=True,
            remediation_push_to_github=False,
            remediation_command_timeout=120,
            remediation_default_cwd=".",
            model_auto_repair_enabled=True,
            repair_command="",
        ),
    )
    celery_app.conf.task_always_eager = True

    with TestClient(app) as client:
        response = client.post(
            "/tasks",
            json={
                "spec": {
                    "type": "nova_problem_remediation",
                    "problem": "tests failed and code must be repaired",
                    "requires_implementation": True,
                    "verification_commands": ["python --version"],
                },
            },
        )
        task_id = response.json()["task_id"]
        events = client.get(f"/tasks/{task_id}/logs").json()["events"]

    assert repair_calls
    assert get_task(task_id)["status"] == "completed"
    assert any(event["event_type"] == "model_auto_repair_completed" for event in events)


def test_worker_python_commands_use_worker_interpreter():
    command = _normalize_worker_command("python -m pytest -q")

    assert command.endswith("-m pytest -q")
    assert "python" in command.lower()
    assert command != "python -m pytest -q"


def test_github_actions_monitor_enqueues_failed_run_once(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "workflow_runs": [
                    {
                        "id": 12345,
                        "html_url": "https://github.com/owner/repo/actions/runs/12345",
                        "name": "CI",
                        "run_number": 9,
                        "head_branch": "main",
                        "head_sha": "abc123",
                        "conclusion": "failure",
                    }
                ]
            }

    enqueued: list[dict] = []

    def fake_apply_async(*, args, kwargs, task_id):
        enqueued.append({"args": args, "kwargs": kwargs, "task_id": task_id})

    monkeypatch.setattr("app.tasks.worker.requests.get", lambda *args, **kwargs: Response())
    monkeypatch.setattr("app.tasks.worker.run_task.apply_async", fake_apply_async)
    monkeypatch.setattr(
        "app.tasks.worker.settings",
        SimpleNamespace(
            github_monitor_enabled=True,
            github_monitor_repos=["owner/repo"],
            github_monitor_lookback_runs=20,
            github_monitor_project_id=11,
            github_monitor_user_id=22,
            github_monitor_cwd=".",
            github_monitor_implementation_commands=["python -m pytest -q"],
            github_monitor_verification_commands=["python -m pytest -q"],
            model_auto_repair_enabled=False,
            repair_command="",
            github_token=None,
        ),
    )

    first = monitor_github_actions.run()
    second = monitor_github_actions.run()

    assert first["status"] == "completed"
    assert len(first["enqueued"]) == 1
    assert second["enqueued"] == []
    assert len(enqueued) == 1
    spec = enqueued[0]["args"][0]
    assert spec["type"] == "nova_problem_remediation"
    assert spec["source"] == "github_actions_monitor"
    assert spec["github_run_id"] == 12345
    assert get_task(enqueued[0]["task_id"])["status"] == "queued"
    incidents = list_github_action_incidents()
    assert any(item["repo"] == "owner/repo" and item["run_id"] == 12345 for item in incidents)


def test_github_actions_monitor_uses_repair_command_when_configured(monkeypatch):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "workflow_runs": [
                    {
                        "id": 67890,
                        "html_url": "https://github.com/owner/repair/actions/runs/67890",
                        "name": "CI",
                        "run_number": 10,
                        "head_branch": "release",
                        "head_sha": "def456",
                        "conclusion": "failure",
                    }
                ]
            }

    enqueued: list[dict] = []

    def fake_apply_async(*, args, kwargs, task_id):
        enqueued.append({"args": args, "kwargs": kwargs, "task_id": task_id})

    monkeypatch.setattr("app.tasks.worker.requests.get", lambda *args, **kwargs: Response())
    monkeypatch.setattr("app.tasks.worker.run_task.apply_async", fake_apply_async)
    monkeypatch.setattr(
        "app.tasks.worker.settings",
        SimpleNamespace(
            github_monitor_enabled=True,
            github_monitor_repos=["owner/repair"],
            github_monitor_lookback_runs=20,
            github_monitor_project_id=11,
            github_monitor_user_id=22,
            github_monitor_cwd=".",
            github_monitor_implementation_commands=[],
            github_monitor_verification_commands=["python -m pytest -q"],
            model_auto_repair_enabled=True,
            repair_command="repair-agent --repo {repo} --run {run_id} --branch {branch}",
            github_token=None,
        ),
    )

    result = monitor_github_actions.run()

    assert len(result["enqueued"]) == 1
    spec = enqueued[0]["args"][0]
    assert spec["requires_implementation"] is False
    assert spec["implementation_commands"] == [
        "repair-agent --repo owner/repair --run 67890 --branch release"
    ]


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
