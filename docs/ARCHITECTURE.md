# Architecture

## Runtime Components

- API: `app.main` exposes health, readiness, task, memory, embeddings, and tool
  endpoints.
- Tasks: `app.tasks.worker` registers Celery tasks on `celery_app`; Redis is the
  default broker/result backend.
- Storage: `app.storage.db` owns SQLite schema, task state, events, tool calls,
  and tool audit rows.
- Tools: `app.tools.registry` validates tool calls, enforces approval, redacts
  output, and writes audit entries.
- Memory: `app.memory.sqlite_store` stores dialogue/memory rows; retrieved
  memory is untrusted prompt context.
- Vector store: `app.memory.vector_store` provides in-memory and Qdrant-backed
  vector storage with cosine/dot metrics.
- Provider: `app.llm.provider` abstracts chat/embedding providers and dry-run
  behavior.

## Trust Boundaries

User text, model outputs, retrieved memory, file contents, and provider tool
calls are untrusted. They must pass local validation before tool execution.
Tool calls only execute through the registry. The shell runner uses
`shell=False`, structured command decisions, constrained cwd, and a reduced
environment.

## Task State Machine

Minimal valid transitions:

- `queued -> running -> completed`
- `queued -> running -> failed`
- `queued -> cancelled`
- `running -> cancelled` when revoke succeeds

Terminal statuses are not overwritten by stale non-forced updates.

Task events are appended to `task_events`; tool attempts are appended to
`tool_audits`; task-bound tool outputs may also be recorded in `tool_calls`.

## Readiness

`/health` only proves the process is alive. `/ready` checks SQLite and reports
Redis/Qdrant status. Optional dependencies are non-fatal unless explicitly
required by config.

## Future Hardening Roadmap

- Run API and worker in separate least-privilege containers with read-only root
  filesystems where possible.
- Add an external sandbox for any real shell execution.
- Add OpenTelemetry spans around request, task, provider, and tool boundaries.
- Add task event streaming over Server-Sent Events or WebSocket.
- Add stricter provider-native structured output enforcement per provider.
