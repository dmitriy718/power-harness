# Nova Harness

Nova Harness runs durable agent tasks through the FastAPI API, Redis/Celery queue,
SQLite audit store, and the Nova worker.

## Problem Remediation Tasks

Submit a remediation task with:

```json
{
  "project_id": 1,
  "user_id": 1,
  "spec": {
    "type": "nova_problem_remediation",
    "problem": "Describe the failure or support request.",
    "repo": "owner/repo",
    "branch": "main",
    "cwd": ".",
    "verification_commands": ["python -m pytest -q"]
  }
}
```

The worker creates a local support ticket, asks Nova to analyze the problem,
writes a plan, runs configured implementation and verification commands, and
closes the ticket when the workflow completes.

## Safety Gates

In production, set:

```env
DRY_RUN=false
NOVA_REMEDIATION_EXECUTE=true
NOVA_REMEDIATION_PUSH_TO_GITHUB=true
NOVA_REMEDIATION_COMMAND_TIMEOUT=300
NOVA_MODEL_AUTO_REPAIR_ENABLED=true
```

With those values, remediation commands run live by default and GitHub publishing
is enabled globally.

Per task, you can still override execution:

```json
{
  "execute": false
}
```

The worker never executes model-generated commands. Live code-changing commands
must be supplied explicitly in `implementation_commands`. Verification commands
come from `verification_commands`, or default to `python -m pytest -q`.

If a task sets `"requires_implementation": true` but does not provide
`implementation_commands`, Nova blocks the task and leaves the ticket open as
`needs_implementation` instead of pretending it changed production code.

## Ticket Inspection

List tickets:

```powershell
Invoke-RestMethod http://127.0.0.1:8080/support-tickets
```

Read one ticket:

```powershell
Invoke-RestMethod http://127.0.0.1:8080/support-tickets/<ticket_key>
```

Task logs remain available at:

```powershell
Invoke-RestMethod http://127.0.0.1:8080/tasks/<task_id>/logs
```

## GitHub Actions Monitor

Nova can monitor GitHub Actions every 10 minutes and hand failed runs to the
remediation worker.

Production `.env`:

```env
NOVA_GITHUB_MONITOR_ENABLED=true
NOVA_GITHUB_MONITOR_REPOS=dmitriy718/power-harness
NOVA_GITHUB_MONITOR_INTERVAL_SECONDS=600
NOVA_GITHUB_MONITOR_LOOKBACK_RUNS=20
NOVA_GITHUB_MONITOR_PROJECT_ID=1
NOVA_GITHUB_MONITOR_USER_ID=1
NOVA_GITHUB_MONITOR_CWD=.
NOVA_GITHUB_MONITOR_VERIFICATION_COMMANDS=python -m pytest -q
NOVA_MODEL_AUTO_REPAIR_ENABLED=true
NOVA_REPAIR_COMMAND=
GITHUB_TOKEN=
```

For private repositories or higher rate limits, set `GITHUB_TOKEN`.

The monitor dedupes by `(repo, GitHub Actions run id)`. One failed run creates
one remediation task, even if the monitor sees the same failed run again.

Run the scheduler locally:

```powershell
.\.venv\Scripts\celery -A app.tasks.worker:celery_app beat --loglevel=info
```

Run with Docker:

```powershell
docker compose up -d api worker beat redis qdrant
```

Inspect claimed GitHub failures:

```powershell
Invoke-RestMethod http://127.0.0.1:8080/github-action-incidents
```

### Repair Command

When `NOVA_MODEL_AUTO_REPAIR_ENABLED=true`, Nova has a built-in bounded repair
path:

1. Run the verification command.
2. Send the failure output and a repository file sample to Nova.
3. Require strict JSON exact-match file edits.
4. Apply only exact replacements inside the configured repository root.
5. Run verification again.

Nova does not run model-generated shell commands. Shell execution remains limited
to configured implementation, verification, and GitHub publish commands.

For an external coding agent or custom repair script, configure
`NOVA_REPAIR_COMMAND`.

To let the monitor hand failures to an actual coding/repair model, configure
`NOVA_REPAIR_COMMAND`. Nova injects the failed run context into placeholders:

```env
NOVA_REPAIR_COMMAND=repair-agent --repo {repo} --branch {branch} --run-url {run_url}
```

Available placeholders:

```text
{repo}
{workflow}
{run_id}
{run_number}
{branch}
{commit}
{conclusion}
{run_url}
```

If model auto-repair is disabled and neither `NOVA_REPAIR_COMMAND` nor
`NOVA_GITHUB_MONITOR_IMPLEMENTATION_COMMANDS` is configured, Nova still opens
the ticket and analyzes the failure, but it marks the remediation as requiring
an implementation path instead of pretending a fix happened.
