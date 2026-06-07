from fastapi.testclient import TestClient
from app.main import app


def test_health():
    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json().get("status") == "ok"


def test_ready_reports_optional_dependency_checks():
    with TestClient(app) as client:
        response = client.get("/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert "db" in body["checks"]
    assert "redis" in body["checks"]
    assert "qdrant" in body["checks"]


def test_request_id_header_round_trips():
    with TestClient(app) as client:
        response = client.get("/health", headers={"x-request-id": "test-request-id"})

    assert response.headers["x-request-id"] == "test-request-id"


def test_memory_save_and_search_api():
    with TestClient(app) as client:
        r = client.post(
            "/memory/save",
            json={
                "project_id": 1,
                "kind": "episodic",
                "content": "Remember the blue widget design.",
            },
        )
        assert r.status_code == 200
        mid = r.json().get("id")
        assert isinstance(mid, int)

        r2 = client.post("/memory/search", json={"q": "blue widget"})
        assert r2.status_code == 200
        assert isinstance(r2.json().get("results"), list)


def test_tools_list():
    with TestClient(app) as client:
        r = client.get("/tools/list")
        assert r.status_code == 200
        assert isinstance(r.json().get("tools"), list)


def test_workflow_endpoint_can_run_tool_and_generate_reply():
    with TestClient(app) as client:
        response = client.post(
            "/workflow",
            json={
                "prompt": "List the repository files and summarize the result.",
                "project_id": 1,
                "tool": "list_files",
                "tool_args": ["."],
                "approval": True,
            },
        )
        assert response.status_code == 200
        result = response.json()
        assert "reply" in result
        assert "tool_result" in result
        assert isinstance(result["tool_result"], list)
