# Nova Agent Runtime

Nova is a FastAPI-based local agent harness with SQLite task state, Celery task
execution, guarded tools, memory/vector storage, and dry-run LLM/provider
adapters. It is designed for local development and CI without paid credentials.

## Safety Defaults

- `DRY_RUN=true` by default.
- Filesystem tools are contained under `TOOL_ALLOWED_ROOT`.
- Real file writes require approval.
- Real shell execution requires approval.
- Hard-blocked shell commands stay blocked even with approval.
- Tool attempts are audited with redacted arguments and results.
- Retrieved memory is treated as untrusted context, not instructions.

## Windows PowerShell Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt
Copy-Item .env.example .env
.\.venv\Scripts\python -c "from app.storage.db import init_db; init_db()"
.\.venv\Scripts\uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload
```

## POSIX Setup

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env
python -c "from app.storage.db import init_db; init_db()"
uvicorn app.main:app --host 127.0.0.1 --port 8080 --reload
```

## Docker Compose

```bash
cp .env.example .env
docker compose config
docker compose build api worker
docker compose up api worker redis qdrant
```

The API is bound to `127.0.0.1:8080`. Redis and Qdrant are exposed on localhost
for local development. Persistent SQLite and Qdrant data use named volumes.

## Celery Worker

Local worker with Redis running:

```powershell
.\.venv\Scripts\celery -A app.tasks.worker:celery_app worker -Q nova --loglevel=info
```

POSIX:

```bash
celery -A app.tasks.worker:celery_app worker -Q nova --loglevel=info
```

The worker and API share the same SQLite task state store. Tests can keep using
Celery eager mode without Redis.

## Health And Readiness

- `GET /health`: process is alive.
- `GET /ready`: DB initialized and optional Redis/Qdrant checks reported.

Redis/Qdrant readiness is non-fatal unless `REQUIRE_REDIS=true` or
`REQUIRE_QDRANT=true`.

## Tests

```bash
python -m ruff check .
python -m mypy app
python -m pytest -q
```

Optional integration tests:

```bash
docker compose up -d redis qdrant
RUN_INTEGRATION=1 python -m pytest -q -m integration
```

## Configuration

Configuration is loaded from `.env` with real environment variables taking
precedence. Start from `.env.example`. Do not commit `.env` or real secrets.

Key values:

- `DATABASE_URL=sqlite:///./data/nova_agent.db`
- `REDIS_URL=redis://localhost:6379/0`
- `QDRANT_URL=http://localhost:6333`
- `VECTOR_DIM=128`
- `VECTOR_METRIC=cosine`

## Troubleshooting

- Compose says `.env` is missing: this is optional, but copying `.env.example`
  makes local values explicit.
- Worker cannot connect to Redis: start `docker compose up -d redis` or set
  `REDIS_URL` to a reachable broker.
- Qdrant tests skip: set `RUN_INTEGRATION=1` and ensure Qdrant is reachable.
- Shell commands are blocked: inspect the structured result or `tool_audits`
  row; hard-blocked commands cannot be approved through the app.

## More Detail

- Security model: `SECURITY.md`
- Architecture and trust boundaries: `docs/ARCHITECTURE.md`
- Agent instructions for future Codex runs: `AGENTS.md`
