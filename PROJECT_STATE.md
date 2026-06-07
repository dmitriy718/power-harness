# Project State

Last updated: 2026-06-07

## Canonical Worktree

- Canonical project path: `./ai-dev-canonical`
- Canonical branch: `consolidation/main-project`
- Last verified code commit before this state document: `7def0432684646b2e673da7749be330eb352ea17`
- Primary remote: `origin https://github.com/dmitriy718/power-harness.git`

Use this worktree for future development. Do not edit random `.codex` worktrees
unless you are intentionally inspecting or recovering old work.

## Consolidation Backup

Backup created before consolidation:

`./.codex\worktrees\f5b6\repo_consolidation_backup_20260607_014442`

Recovery artifacts:

- Full refs bundle: `./.codex\worktrees\f5b6\repo_consolidation_backup_20260607_014442\repo_all_refs.bundle`
- Uncommitted patch: `./.codex\worktrees\f5b6\repo_consolidation_backup_20260607_014442\uncommitted.patch`
- Staged patch: `./.codex\worktrees\f5b6\repo_consolidation_backup_20260607_014442\staged.patch`

Example recovery checks:

```powershell
git bundle verify ./.codex\worktrees\f5b6\repo_consolidation_backup_20260607_014442\repo_all_refs.bundle
git clone ./.codex\worktrees\f5b6\repo_consolidation_backup_20260607_014442\repo_all_refs.bundle ./ai-dev-recovered
git -C ./ai-dev-recovered apply --check ./.codex\worktrees\f5b6\repo_consolidation_backup_20260607_014442\uncommitted.patch
```

## Verified Environment

- Python: `3.12.10`
- OS: `Windows-11-10.0.26200-SP0`
- Git: `2.54.0.windows.1`
- Docker: `29.4.3`
- Docker Compose: `v5.1.3`

## Verification Results

Run from `./ai-dev-canonical`.

```powershell
python -m ruff check .
# All checks passed!

python -m mypy app
# Success: no issues found in 34 source files

python -m pytest -q
# 96 passed, 2 skipped in 5.06s

docker compose config
# Valid compose configuration.

docker compose build api worker
# Built ai-dev-canonical-api and ai-dev-canonical-worker successfully.

docker compose up -d api worker redis qdrant
# API, worker, Redis, and Qdrant started successfully.

Invoke-RestMethod http://127.0.0.1:8080/health
# {"status":"ok"}

Invoke-RestMethod http://127.0.0.1:8080/ready
# {"status":"ready","checks":{"db":{"ok":true},"redis":{"ok":true},"qdrant":{"ok":true,"status_code":200}}}

$env:RUN_INTEGRATION='1'; python -m pytest -q -m integration
# 2 passed, 96 deselected in 54.64s

docker compose down
# Stack stopped and removed cleanly.
```

## Local Development Commands

Windows PowerShell:

```powershell
cd ./ai-dev-canonical
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m mypy app
python -m pytest -q
```

POSIX shell:

```sh
cd /path/to/ai-dev-canonical
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m mypy app
python -m pytest -q
```

Docker stack:

```powershell
cd ./ai-dev-canonical
docker compose config
docker compose build api worker
docker compose up -d api worker redis qdrant
Invoke-RestMethod http://127.0.0.1:8080/health
Invoke-RestMethod http://127.0.0.1:8080/ready
$env:RUN_INTEGRATION='1'; python -m pytest -q -m integration
docker compose down
```

## Project Map

- Application code: `app\`
- Tests: `tests\`
- Architecture notes: `docs\ARCHITECTURE.md`
- Security notes: `SECURITY.md`
- Release checklist: `RELEASE_CHECKLIST.md`
- Runtime defaults and environment placeholders: `.env.example`
- Docker stack: `Dockerfile`, `docker-compose.yml`

## Safety Defaults

- Local API binds to `127.0.0.1` by default.
- Keep `DRY_RUN=true` as the default local behavior.
- Do not commit secrets. Use `.env.example` placeholders.
- Treat tool arguments, retrieved memory, file contents, and user input as
  untrusted.
- Do not bypass `app.security.command_guard` or the tool registry approval
  model.
- Do not add `shell=True` for untrusted input.
- Preserve redaction behavior for audit/log paths.
- Run security regression tests after changes to command execution, filesystem
  containment, approval checks, redaction, audit storage, memory retrieval, or
  provider/tool wiring.
