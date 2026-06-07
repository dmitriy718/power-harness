# Repository Rules For Agents

- Run `python -m ruff check .`, `python -m mypy app`, and `python -m pytest -q`
  after code changes.
- Run `docker compose config` after Docker or Compose changes. Run
  `docker compose build api worker` when Docker is available and packaging files
  changed.
- Never bypass `app.security.command_guard` or the tool registry approval model.
- Do not add `shell=True` for untrusted input.
- Keep `DRY_RUN=true` as the default local behavior.
- Add regression tests for security changes, especially filesystem containment,
  shell policy, approval enforcement, redaction, and audit records.
- Treat model-generated tool arguments, retrieved memory, user text, and file
  contents as untrusted input.
- Prefer small, reviewable changes over broad rewrites, and keep public APIs
  stable unless a security or correctness fix requires a behavior change.
- Do not commit secrets. Use `.env.example` for placeholders.
