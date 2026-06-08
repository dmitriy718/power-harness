from contextlib import asynccontextmanager
import json
import sqlite3
import time
import uuid as _uuid
from typing import Any, Dict, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from .config import settings
from .observability.logging import get_logger
from .schemas import ToolRunRequest
from .security.redaction import redact
from .storage.db import (
    DB_PATH,
    add_task_event,
    add_tool_call,
    get_task,
    get_support_ticket,
    init_db,
    insert_task,
    list_github_action_incidents,
    list_support_tickets,
    update_task_status,
)
from .tools import registry as tools_registry
from .memory import sqlite_store
from .tasks.worker import run_task
from .tasks.queue import celery_app
from .agent.graph import NovaAgent

logger = get_logger()

@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        logger.info("Initializing DB")
        init_db()
    except Exception:
        logger.exception("Database initialization failed during startup")
        raise
    yield

app = FastAPI(title="Nova Agent Runtime", lifespan=lifespan)

agent = NovaAgent()


@app.middleware("http")
async def add_request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or str(_uuid.uuid4())
    started = time.monotonic()
    response = await call_next(request)
    duration_ms = int((time.monotonic() - started) * 1000)
    response.headers["x-request-id"] = request_id
    logger.info(
        "request completed",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response


def _json_text(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    except TypeError as exc:
        raise HTTPException(status_code=400, detail=f"spec is not JSON serializable: {exc}") from exc


def _payload_task_spec(payload: Dict[str, Any]) -> Dict[str, Any]:
    spec = payload["spec"] if "spec" in payload else payload
    if spec is None:
        return {}
    if not isinstance(spec, dict):
        raise HTTPException(status_code=400, detail="spec must be an object")
    return spec


def _stored_task_spec(task: Dict[str, Any]) -> Dict[str, Any]:
    raw_spec = task.get("spec") or "{}"
    try:
        spec = json.loads(raw_spec)
    except json.JSONDecodeError as exc:
        raise ValueError("stored task spec is not valid JSON") from exc
    if not isinstance(spec, dict):
        raise ValueError("stored task spec must be a JSON object")
    return spec


@app.get("/health")
async def health():
    return JSONResponse({"status": "ok"})


def _check_db() -> Dict[str, Any]:
    try:
        init_db()
        return {"ok": True}
    except Exception as exc:
        logger.exception("readiness DB check failed")
        return {"ok": False, "error": str(redact(str(exc)))}


def _check_redis() -> Dict[str, Any]:
    if not settings.redis_url:
        return {"ok": not settings.require_redis, "skipped": True}
    try:
        import redis

        client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1)
        client.ping()
        return {"ok": True}
    except Exception as exc:
        return {
            "ok": not settings.require_redis,
            "required": settings.require_redis,
            "error": str(redact(str(exc))),
        }


def _check_qdrant() -> Dict[str, Any]:
    if not settings.qdrant_url:
        return {"ok": not settings.require_qdrant, "skipped": True}
    try:
        import requests

        response = requests.get(f"{settings.qdrant_url.rstrip('/')}/collections", timeout=1)
        return {"ok": response.status_code < 500, "status_code": response.status_code}
    except Exception as exc:
        return {
            "ok": not settings.require_qdrant,
            "required": settings.require_qdrant,
            "error": str(redact(str(exc))),
        }


@app.get("/ready")
async def ready():
    checks = {"db": _check_db(), "redis": _check_redis(), "qdrant": _check_qdrant()}
    ok = all(item.get("ok") for item in checks.values())
    status_code = 200 if ok else 503
    return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks}, status_code=status_code)


@app.get("/metrics")
async def metrics():
    return JSONResponse({"uptime": 0})


@app.post("/chat")
async def chat(payload: Dict[str, Any]):
    project_id = payload.get("project_id")
    message = payload.get("message")
    if not message:
        raise HTTPException(status_code=400, detail="message required")
    try:
        reply = agent.respond(message, project_id=project_id)
    except Exception as exc:
        logger.exception("Agent response failed")
        raise HTTPException(status_code=500, detail=str(redact(str(exc))))
    return {"reply": reply, "echo": message}


@app.post("/tasks")
async def create_task(payload: Dict[str, Any], background_tasks: BackgroundTasks):
    spec = _payload_task_spec(payload)
    uid = str(_uuid.uuid4())
    project_id = payload.get("project_id", 0)
    user_id = payload.get("user_id", 0)
    # persist task
    insert_task(uid, project_id, user_id, "queued", _json_text(spec))
    add_task_event(
        uid,
        "task_created",
        {"spec": spec, "project_id": project_id, "user_id": user_id},
    )
    # enqueue worker task
    try:
        run_task.apply_async(
            args=(spec,),
            kwargs={"project_id": project_id, "user_id": user_id},
            task_id=uid,
        )
    except Exception as exc:
        logger.exception("Failed to enqueue task")
        update_task_status(uid, "failed", force=True)
        add_task_event(uid, "task_enqueue_failed", {"error": "enqueue failed"})
        raise HTTPException(status_code=500, detail=str(redact(str(exc))))
    return {"task_id": uid, "status": "queued"}


@app.get("/tasks/{task_id}")
async def read_task(task_id: str):
    t = get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="task not found")
    # attempt to get celery state
    try:
        if celery_app.conf.task_always_eager:
            state = t.get("status")
        else:
            res = celery_app.AsyncResult(task_id)
            state = res.state
    except Exception:
        logger.exception("Failed to retrieve Celery state")
        state = t.get("status")
    return {"task": t, "state": state}


@app.post("/tasks/{task_id}/resume")
async def resume_task(task_id: str):
    t = get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="task not found")
    try:
        # simple resume strategy: enqueue a new task with same spec
        spec = _stored_task_spec(t)
        update_task_status(task_id, "queued", force=True)
        run_task.apply_async(
            args=(spec,),
            kwargs={
                "project_id": t.get("project_id") or 0,
                "user_id": t.get("user_id") or 0,
            },
            task_id=task_id,
        )
        add_task_event(task_id, "task_resumed", {"spec": spec})
    except ValueError as exc:
        logger.warning("Invalid stored task spec for %s: %s", task_id, exc)
        update_task_status(task_id, "failed", force=True)
        add_task_event(task_id, "task_resume_failed", {"error": str(exc)})
        raise HTTPException(status_code=500, detail=str(redact(str(exc)))) from exc
    except Exception as exc:
        logger.exception("Failed to resume task")
        update_task_status(task_id, "failed", force=True)
        add_task_event(task_id, "task_resume_failed", {"error": "resume failed"})
        raise HTTPException(status_code=500, detail=str(redact(str(exc))))
    return {"task_id": task_id, "status": "resumed"}


@app.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str):
    if not get_task(task_id):
        raise HTTPException(status_code=404, detail="task not found")
    try:
        celery_app.control.revoke(task_id, terminate=True)
        add_task_event(task_id, "task_cancelled", {"revoked": True})
    except Exception as exc:
        logger.exception("Revoke failed")
        add_task_event(task_id, "task_cancel_failed", {"error": str(exc)})
    update_task_status(task_id, "cancelled")
    return {"task_id": task_id, "status": "cancelled"}


@app.get("/tasks/{task_id}/logs")
async def task_logs(task_id: str):
    t = get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="task not found")
    # fetch tool_calls and events
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("SELECT tc.* FROM tool_calls tc JOIN tasks t ON tc.task_id = t.id WHERE t.uuid = ? ORDER BY tc.id ASC", (task_id,))
    calls = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT * FROM task_events WHERE task_id = (SELECT id FROM tasks WHERE uuid = ?) ORDER BY id ASC", (task_id,))
    events = [dict(r) for r in cur.fetchall()]
    conn.close()
    return {"tool_calls": calls, "events": events}


@app.get("/support-tickets")
async def support_tickets(project_id: Optional[int] = None, status: Optional[str] = None, limit: int = 50):
    return {"tickets": list_support_tickets(project_id=project_id, status=status, limit=limit)}


@app.get("/support-tickets/{ticket_key}")
async def support_ticket(ticket_key: str):
    ticket = get_support_ticket(ticket_key)
    if not ticket:
        raise HTTPException(status_code=404, detail="support ticket not found")
    return {"ticket": ticket}


@app.get("/github-action-incidents")
async def github_action_incidents(limit: int = 50):
    return {"incidents": list_github_action_incidents(limit=limit)}


@app.post("/memory/save")
async def memory_save(payload: Dict[str, Any]):
    project_id = payload.get("project_id") or 0
    kind = payload.get("kind") or "episodic"
    content = payload.get("content")
    if not content:
        raise HTTPException(status_code=400, detail="content required")
    mid = sqlite_store.SQLiteMemoryStore().save_memory(project_id, kind, content)
    return {"id": mid}


@app.post("/memory/search")
async def memory_search(payload: Dict[str, Any]):
    q = payload.get("q") or payload.get("query")
    if not q:
        raise HTTPException(status_code=400, detail="query required")
    res = sqlite_store.SQLiteMemoryStore().search(q)
    return {"results": res}


@app.get("/memory/list")
async def memory_list(project_id: Optional[int] = None):
    res = sqlite_store.SQLiteMemoryStore().list(project_id)
    return {"results": res}


@app.delete("/memory/{memory_id}")
async def memory_delete(memory_id: int):
    sqlite_store.SQLiteMemoryStore().delete(memory_id)
    return {"ok": True}


@app.post("/tools/run")
async def tools_run(payload: ToolRunRequest):
    name = payload.name
    args = payload.args
    kwargs = dict(payload.kwargs)
    approval = payload.approval
    task_uuid = payload.task_id
    try:
        out = tools_registry.run(
            name,
            *args,
            approval=approval,
            _project_id=payload.project_id,
            _task_id=task_uuid,
            **kwargs,
        )
        # audit
        try:
            if task_uuid:
                add_tool_call(task_uuid, name, {"args": args, "kwargs": kwargs}, out)
        except Exception:
            logger.exception("audit write failed")
        return {"ok": True, "output": out}
    except KeyError:
        raise HTTPException(status_code=404, detail="tool not found")
    except PermissionError as e:
        logger.warning("tool approval required: %s", name)
        raise HTTPException(status_code=403, detail=str(redact(str(e))))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(redact(str(exc))))
    except Exception as exc:
        logger.exception("tool run failed")
        raise HTTPException(status_code=500, detail=str(redact(str(exc))))


@app.get("/tools/list")
async def tools_list():
    return {"tools": list(tools_registry.tools.keys())}


@app.post("/workflow")
async def workflow(payload: Dict[str, Any]):
    prompt = payload.get("prompt")
    project_id = payload.get("project_id")
    tool_name = payload.get("tool")
    tool_args = payload.get("tool_args", [])
    tool_kwargs = payload.get("tool_kwargs", {})
    approval = payload.get("approval", False)
    task_uuid = payload.get("task_id")
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt required")
    if task_uuid:
        add_task_event(task_uuid, "workflow_started", {"prompt": prompt, "tool": tool_name, "project_id": project_id})
    tool_result = None
    if tool_name:
        try:
            tool_result = tools_registry.run(
                tool_name,
                *tool_args,
                approval=approval,
                _project_id=project_id,
                _task_id=task_uuid,
                **tool_kwargs,
            )
            if task_uuid:
                add_tool_call(
                    task_uuid,
                    tool_name,
                    {"args": tool_args, "kwargs": tool_kwargs},
                    tool_result,
                )
                add_task_event(
                    task_uuid,
                    "tool_executed",
                    {"tool": tool_name, "result": str(tool_result)},
                )
        except KeyError:
            raise HTTPException(status_code=404, detail="tool not found")
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(redact(str(e))))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(redact(str(exc))))
        except Exception as exc:
            logger.exception("workflow tool failed")
            raise HTTPException(status_code=500, detail=str(redact(str(exc))))
    try:
        reply = agent.respond(prompt, project_id=project_id)
    except Exception as exc:
        logger.exception("Workflow response failed")
        raise HTTPException(status_code=500, detail=str(redact(str(exc))))
    if task_uuid:
        add_task_event(task_uuid, "workflow_completed", {"reply": reply})
    return {"reply": reply, "tool_result": tool_result}


@app.post("/embeddings/index")
async def embeddings_index(payload: Dict[str, Any]):
    collection = payload.get("collection")
    texts = payload.get("texts")
    ids = payload.get("ids")
    project_id = payload.get("project_id")
    kind = payload.get("kind", "document")
    source = payload.get("source", "api")
    if not collection or not texts:
        raise HTTPException(status_code=400, detail="collection and texts required")
    try:
        from .memory.embeddings_pipeline import index_texts

        ok = index_texts(
            collection,
            texts,
            ids=ids,
            project_id=project_id,
            kind=kind,
            source=source,
        )
        return {"ok": bool(ok)}
    except Exception as exc:
        logger.exception("embeddings index failed")
        raise HTTPException(status_code=500, detail=str(redact(str(exc))))


@app.post("/embeddings/query")
async def embeddings_query(payload: Dict[str, Any]):
    collection = payload.get("collection")
    query = payload.get("query")
    top_k = int(payload.get("top_k", 5))
    if not collection or not query:
        raise HTTPException(status_code=400, detail="collection and query required")
    try:
        from .memory.embeddings_pipeline import query_similar

        res = query_similar(collection, query, top_k=top_k)
        return {"results": res}
    except Exception as exc:
        logger.exception("embeddings query failed")
        raise HTTPException(status_code=500, detail=str(redact(str(exc))))
