import re
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import requests

from .queue import celery_app
from ..config import settings
from ..observability.logging import get_logger
from ..storage.db import (
    add_task_event,
    claim_github_action_incident,
    close_support_ticket,
    create_support_ticket,
    insert_task,
    mark_github_action_incident_enqueued,
    update_support_ticket,
    update_task_status,
)
from ..tools import registry as tools_registry
from ..tools.filesystem import safe_path, write_file

logger = get_logger("tasks.worker")

FAILED_ACTION_CONCLUSIONS = {"action_required", "cancelled", "failure", "startup_failure", "timed_out"}
REPAIR_FILE_EXTENSIONS = {".py", ".toml", ".txt", ".md", ".json", ".yaml", ".yml"}


def _task_steps(spec: dict) -> int:
    raw_steps = spec.get("steps", 3)
    steps = int(raw_steps)
    if steps < 0:
        raise ValueError("steps must be greater than or equal to 0")
    return steps


def _list_value(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    raise TypeError("command lists must be strings or arrays of strings")


def _bool_value(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _safe_branch_name(value: str) -> str:
    branch = re.sub(r"[^A-Za-z0-9._/-]+", "-", value.strip()).strip("-/.")[:80]
    return branch or "nova-remediation"


def _normalize_worker_command(command: str) -> str:
    stripped = command.strip()
    if stripped == "python" or stripped.startswith("python "):
        suffix = stripped[len("python") :].lstrip()
        return f'"{sys.executable}" {suffix}'.strip()
    return command


def _run_shell_step(
    task_id: str,
    *,
    event_type: str,
    command: str,
    cwd: str,
    execute: bool,
    timeout: int,
) -> dict[str, Any]:
    command = _normalize_worker_command(command)
    result = tools_registry.run(
        "run_shell",
        cmd=command,
        cwd=cwd,
        timeout=timeout,
        dry_run=not execute,
        approval=execute,
        _task_id=task_id,
    )
    add_task_event(
        task_id,
        event_type,
        {
            "command": command,
            "returncode": result.get("returncode"),
            "blocked": result.get("blocked"),
            "timed_out": result.get("timed_out"),
            "dry_run": result.get("dry_run"),
        },
    )
    return result


def _agent_analysis(problem: str, repo: str, branch: str, project_id: int) -> str:
    from ..agent.graph import NovaAgent

    return NovaAgent().respond(
        (
            "A support problem was opened for Nova.\n"
            f"Repository: {repo}\n"
            f"Branch: {branch}\n"
            f"Problem: {problem}\n\n"
            "Explain the problem, answer any direct question in it, suggest the next practical fix, "
            "and call out what evidence should be gathered before changing code."
        ),
        project_id=project_id,
    )


def _extract_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("model did not return a JSON object")
    parsed = json.loads(stripped[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("model repair response must be a JSON object")
    return parsed


def _repo_file_sample(cwd: str, limit: int = 120) -> list[str]:
    root = safe_path(cwd, must_exist=True)
    if not root.is_dir():
        return []
    blocked_parts = {".git", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "data"}
    files: list[str] = []
    for path in root.rglob("*"):
        if len(files) >= limit:
            break
        if not path.is_file() or path.suffix.lower() not in REPAIR_FILE_EXTENSIONS:
            continue
        rel = path.relative_to(root)
        if any(part in blocked_parts for part in rel.parts):
            continue
        files.append(str(rel).replace("\\", "/"))
    return files


def _repair_context_files(cwd: str, files: list[str], output: str, limit: int = 8) -> dict[str, str]:
    candidates = [
        "requirements.txt",
        "requirements-dev.txt",
        "pyproject.toml",
        ".github/workflows/ci.yml",
    ]
    mentioned = re.findall(r"([A-Za-z0-9_./\\\\-]+\\.(?:py|txt|toml|ya?ml|json|md))", output)
    candidates.extend(path.replace("\\", "/") for path in mentioned)
    candidates.extend(files[:20])

    root = safe_path(cwd, must_exist=True)
    context: dict[str, str] = {}
    for rel_path in candidates:
        if len(context) >= limit:
            break
        normalized = rel_path.strip().replace("\\", "/")
        if not normalized or normalized in context:
            continue
        try:
            target = safe_path(root / Path(normalized), must_exist=True)
        except PermissionError:
            continue
        if not target.is_file() or target.suffix.lower() not in REPAIR_FILE_EXTENSIONS:
            continue
        try:
            content = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        context[normalized] = content[:5000]
    return context


def _apply_exact_repair_edits(task_id: str, cwd: str, edits: list[Any]) -> int:
    applied = 0
    root = safe_path(cwd, must_exist=True)
    for raw_edit in edits[:5]:
        if not isinstance(raw_edit, dict):
            continue
        rel_path = str(raw_edit.get("path") or "")
        find_text = str(raw_edit.get("find") or "")
        replace_text = str(raw_edit.get("replace") or "")
        if not rel_path or not find_text:
            continue
        target = safe_path(root / Path(rel_path), must_exist=True)
        if not target.is_file():
            continue
        content = target.read_text(encoding="utf-8")
        if find_text not in content:
            add_task_event(task_id, "model_repair_edit_skipped", {"path": rel_path, "reason": "find text not present"})
            continue
        updated = content.replace(find_text, replace_text, 1)
        write_file(str(target), updated, dry_run=False)
        applied += 1
        add_task_event(task_id, "model_repair_edit_applied", {"path": rel_path})
    return applied


def _run_model_auto_repair(
    task_id: str,
    *,
    problem: str,
    cwd: str,
    verification_commands: list[str],
    project_id: int,
    timeout: int,
) -> dict[str, Any]:
    if not verification_commands:
        return {"status": "skipped", "reason": "no verification command"}

    probe = _run_shell_step(
        task_id,
        event_type="model_repair_probe_completed",
        command=verification_commands[0],
        cwd=cwd,
        execute=True,
        timeout=timeout,
    )
    if probe.get("returncode") == 0 and not probe.get("blocked"):
        return {"status": "not_needed", "applied": 0}

    files = _repo_file_sample(cwd)
    combined_output = f"{probe.get('stdout') or ''}\n{probe.get('stderr') or ''}"
    context_files = _repair_context_files(cwd, files, combined_output)
    from ..agent.graph import NovaAgent

    prompt = (
        "You are Nova's production code repair model. A verification command failed.\n"
        "Return only JSON with this schema:\n"
        "{\"edits\":[{\"path\":\"relative/path\",\"find\":\"exact existing text\",\"replace\":\"replacement text\"}],\"rationale\":\"short reason\"}\n\n"
        "Rules: use exact-match replacement only; do not propose shell commands; edit at most five files; "
        "prefer the smallest safe fix.\n\n"
        f"Problem:\n{problem}\n\n"
        f"Verification command: {verification_commands[0]}\n"
        f"Return code: {probe.get('returncode')}\n"
        f"Stdout:\n{str(probe.get('stdout') or '')[-6000:]}\n\n"
        f"Stderr:\n{str(probe.get('stderr') or '')[-6000:]}\n\n"
        f"Repository files:\n{json.dumps(files[:120])}\n\n"
        f"Relevant file contents for exact-match edits:\n{json.dumps(context_files)}"
    )
    response = NovaAgent().respond(prompt, project_id=project_id)
    add_task_event(task_id, "model_repair_response_received", {"response": response[:2000]})
    parsed = _extract_json_object(response)
    raw_edits = parsed.get("edits", [])
    if not isinstance(raw_edits, list):
        raise ValueError("model repair edits must be a list")
    applied = _apply_exact_repair_edits(task_id, cwd, raw_edits)
    return {"status": "applied" if applied else "no_edits_applied", "applied": applied}


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "nova-harness",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return headers


class _SafeFormat(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _format_repair_command(template: str, values: dict[str, Any]) -> str:
    return template.format_map(_SafeFormat(values))


def _fetch_failed_github_runs(repo: str) -> list[dict[str, Any]]:
    url = f"https://api.github.com/repos/{repo}/actions/runs"
    params: dict[str, str | int] = {
        "status": "completed",
        "per_page": int(settings.github_monitor_lookback_runs),
    }
    response = requests.get(
        url,
        headers=_github_headers(),
        params=params,
        timeout=20,
    )
    response.raise_for_status()
    runs = response.json().get("workflow_runs", [])
    return [
        run
        for run in runs
        if str(run.get("conclusion") or "").lower() in FAILED_ACTION_CONCLUSIONS
    ]


def _remediation_spec_from_github_run(repo: str, run: dict[str, Any]) -> dict[str, Any]:
    workflow_name = str(run.get("name") or run.get("display_title") or "GitHub Actions workflow")
    raw_run_id = run.get("id")
    if raw_run_id is None:
        raise ValueError("GitHub Actions run is missing id")
    run_id = int(raw_run_id)
    run_number = run.get("run_number")
    branch = str(run.get("head_branch") or "main")
    conclusion = str(run.get("conclusion") or "unknown")
    html_url = str(run.get("html_url") or "")
    commit_sha = str(run.get("head_sha") or "")
    title = f"GitHub Actions failure: {repo} {workflow_name} #{run_number or run_id}"
    problem = (
        f"GitHub Actions reported a {conclusion} workflow run.\n"
        f"Repository: {repo}\n"
        f"Workflow: {workflow_name}\n"
        f"Run: {run_number or run_id}\n"
        f"Branch: {branch}\n"
        f"Commit: {commit_sha}\n"
        f"URL: {html_url}\n\n"
        "Investigate the failure, identify the likely root cause, implement the configured repair path, "
        "verify the repository, and publish the fix when configured."
    )
    implementation_commands = settings.github_monitor_implementation_commands
    if not implementation_commands and settings.repair_command:
        implementation_commands = [
            _format_repair_command(
                settings.repair_command,
                {
                    "repo": repo,
                    "workflow": workflow_name,
                    "run_id": run_id,
                    "run_number": run_number or run_id,
                    "branch": branch,
                    "commit": commit_sha,
                    "conclusion": conclusion,
                    "run_url": html_url,
                },
            )
        ]
    return {
        "type": "nova_problem_remediation",
        "title": title,
        "problem": problem,
        "repo": repo,
        "branch": branch,
        "cwd": settings.github_monitor_cwd,
        "requires_implementation": not bool(implementation_commands),
        "auto_repair": settings.model_auto_repair_enabled,
        "implementation_commands": implementation_commands,
        "verification_commands": settings.github_monitor_verification_commands,
        "source": "github_actions_monitor",
        "github_run_id": run_id,
        "github_run_url": html_url,
        "github_conclusion": conclusion,
    }


def _enqueue_remediation_from_github_run(repo: str, run: dict[str, Any]) -> str:
    task_id = str(uuid.uuid4())
    spec = _remediation_spec_from_github_run(repo, run)
    insert_task(
        task_id,
        settings.github_monitor_project_id,
        settings.github_monitor_user_id,
        "queued",
        json.dumps(spec, sort_keys=True, separators=(",", ":")),
    )
    add_task_event(
        task_id,
        "task_created",
        {
            "spec": spec,
            "project_id": settings.github_monitor_project_id,
            "user_id": settings.github_monitor_user_id,
            "source": "github_actions_monitor",
        },
    )
    run_task.apply_async(
        args=(spec,),
        kwargs={
            "project_id": settings.github_monitor_project_id,
            "user_id": settings.github_monitor_user_id,
        },
        task_id=task_id,
    )
    return task_id


@celery_app.task(bind=True)
def monitor_github_actions(self) -> dict[str, Any]:
    if not settings.github_monitor_enabled:
        logger.info("GitHub Actions monitor disabled")
        return {"status": "disabled", "repos": []}
    if not settings.github_monitor_repos:
        logger.warning("GitHub Actions monitor enabled with no repos configured")
        return {"status": "no_repos", "repos": []}

    checked: list[str] = []
    enqueued: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for repo in settings.github_monitor_repos:
        checked.append(repo)
        try:
            failed_runs = _fetch_failed_github_runs(repo)
        except Exception as exc:
            logger.exception("GitHub Actions monitor failed for %s", repo)
            errors.append({"repo": repo, "error": str(exc)})
            continue

        for run in failed_runs:
            raw_run_id = run.get("id")
            if raw_run_id is None:
                logger.warning("Skipping GitHub Actions run without id for %s", repo)
                continue
            run_id = int(raw_run_id)
            claimed = claim_github_action_incident(
                repo=repo,
                run_id=run_id,
                run_url=str(run.get("html_url") or ""),
                workflow_name=str(run.get("name") or run.get("display_title") or ""),
                branch=str(run.get("head_branch") or ""),
                commit_sha=str(run.get("head_sha") or ""),
                conclusion=str(run.get("conclusion") or ""),
            )
            if not claimed:
                continue
            task_id = _enqueue_remediation_from_github_run(repo, run)
            mark_github_action_incident_enqueued(repo, run_id, task_id)
            enqueued.append({"repo": repo, "run_id": run_id, "task_id": task_id})

    return {
        "status": "completed",
        "checked": checked,
        "enqueued": enqueued,
        "errors": errors,
    }


def _run_problem_remediation(task_id: str, spec: dict[str, Any], project_id: int = 0) -> dict[str, Any]:
    problem = str(spec.get("problem") or "Unspecified problem")
    repo = str(spec.get("repo") or "unknown repo")
    branch = str(spec.get("branch") or "main")
    cwd = str(spec.get("cwd") or settings.remediation_default_cwd)
    execute = _bool_value(spec.get("execute"), settings.remediation_execute)
    push_to_github = _bool_value(spec.get("push_to_github"), settings.remediation_push_to_github)
    requires_implementation = _bool_value(spec.get("requires_implementation"), False)
    auto_repair = _bool_value(spec.get("auto_repair"), settings.model_auto_repair_enabled)
    timeout = int(spec.get("command_timeout", settings.remediation_command_timeout))
    ticket_id = f"nova-{task_id[:8]}"
    title = str(spec.get("title") or f"Nova remediation: {problem[:80]}")
    plan = [
        "document problem and source evidence",
        "analyze likely root cause",
        "prepare a focused implementation plan",
        "run approved implementation commands when configured",
        "run verification commands",
        "push branch to GitHub when explicitly enabled",
        "close the ticket only after successful completion",
    ]

    create_support_ticket(
        ticket_key=ticket_id,
        task_uuid=task_id,
        project_id=project_id,
        title=title,
        problem=problem,
    )

    add_task_event(
        task_id,
        "support_ticket_opened",
        {
            "ticket_id": ticket_id,
            "problem": problem,
            "repo": repo,
            "branch": branch,
        },
    )
    add_task_event(task_id, "problem_documented", {"ticket_id": ticket_id, "summary": problem})
    update_support_ticket(ticket_id, status="investigating")

    try:
        suggestion = _agent_analysis(problem, repo, branch, project_id)
    except Exception as exc:
        logger.exception("Nova analysis failed for task %s", task_id)
        suggestion = f"Nova analysis failed before a solution could be generated: {exc}"

    add_task_event(
        task_id,
        "solution_suggested",
        {
            "ticket_id": ticket_id,
            "suggestion": suggestion,
        },
    )
    update_support_ticket(ticket_id, status="planned", solution=suggestion, plan=plan)
    add_task_event(
        task_id,
        "plan_written",
        {
            "ticket_id": ticket_id,
            "plan": plan,
            "execute": execute,
            "production_mode": execute,
            "auto_repair": auto_repair,
        },
    )

    implementation_commands = _list_value(spec.get("implementation_commands"))
    verification_commands = _list_value(spec.get("verification_commands"))
    if not verification_commands:
        verification_commands = [f'"{sys.executable}" -m pytest -q']

    if implementation_commands:
        update_support_ticket(ticket_id, status="implementing")
        for command in implementation_commands:
            result = _run_shell_step(
                task_id,
                event_type="implementation_command_completed",
                command=command,
                cwd=cwd,
                execute=execute,
                timeout=timeout,
            )
            if result.get("returncode") != 0 or result.get("blocked"):
                update_support_ticket(ticket_id, status="failed", resolution=f"Implementation command failed: {command}")
                add_task_event(task_id, "solution_implementation_failed", {"ticket_id": ticket_id, "command": command})
                return {"ticket_id": ticket_id, "status": "failed", "reason": "implementation_failed"}
        add_task_event(task_id, "solution_implemented", {"ticket_id": ticket_id, "mode": "commands", "dry_run": not execute})
    else:
        waiting_payload = {
            "ticket_id": ticket_id,
            "reason": "no implementation_commands provided",
            "requires_implementation": requires_implementation,
            "auto_repair": auto_repair,
        }
        add_task_event(
            task_id,
            "solution_implementation_waiting",
            waiting_payload,
        )
        if auto_repair and execute:
            update_support_ticket(ticket_id, status="auto_repairing")
            try:
                repair_result = _run_model_auto_repair(
                    task_id,
                    problem=problem,
                    cwd=cwd,
                    verification_commands=verification_commands,
                    project_id=project_id,
                    timeout=timeout,
                )
            except Exception as exc:
                logger.exception("model auto-repair failed for task %s", task_id)
                update_support_ticket(ticket_id, status="failed", resolution=f"Model auto-repair failed: {exc}")
                add_task_event(task_id, "model_auto_repair_failed", {"ticket_id": ticket_id, "error": str(exc)})
                return {"ticket_id": ticket_id, "status": "failed", "reason": "model_auto_repair_failed"}
            add_task_event(task_id, "model_auto_repair_completed", {"ticket_id": ticket_id, **repair_result})
            if repair_result.get("status") not in {"applied", "not_needed"} and requires_implementation:
                update_support_ticket(ticket_id, status="needs_implementation", resolution="Model auto-repair did not apply a code change.")
                return {"ticket_id": ticket_id, "status": "blocked", "reason": "model_auto_repair_no_change"}
            add_task_event(task_id, "solution_implemented", {"ticket_id": ticket_id, "mode": "model_auto_repair", **repair_result})
        elif requires_implementation:
            update_support_ticket(
                ticket_id,
                status="needs_implementation",
                resolution="Implementation commands were not provided, so Nova did not mutate production code.",
            )
            return {"ticket_id": ticket_id, "status": "blocked", "reason": "implementation_commands_required"}

    update_support_ticket(ticket_id, status="verifying")
    for command in verification_commands:
        result = _run_shell_step(
            task_id,
            event_type="verification_command_completed",
            command=command,
            cwd=cwd,
            execute=execute,
            timeout=timeout,
        )
        if result.get("returncode") != 0 or result.get("blocked"):
            update_support_ticket(ticket_id, status="failed", resolution=f"Verification failed: {command}")
            add_task_event(task_id, "verification_failed", {"ticket_id": ticket_id, "command": command})
            return {"ticket_id": ticket_id, "status": "failed", "reason": "verification_failed"}

    add_task_event(task_id, "verification_completed", {"ticket_id": ticket_id, "status": "passed", "dry_run": not execute})

    if push_to_github:
        update_support_ticket(ticket_id, status="publishing")
        remediation_branch = _safe_branch_name(str(spec.get("remediation_branch") or f"nova/{ticket_id}"))
        github_commands = _list_value(spec.get("github_commands"))
        if github_commands:
            commands_to_run = github_commands
        else:
            commands_to_run = [
                f"git switch -c {remediation_branch}",
                "git add -- . :!runtime-logs/ :!celerybeat-schedule.bak :!celerybeat-schedule.dat :!celerybeat-schedule.dir",
                "git status --short",
            ]
        for command in commands_to_run:
            result = _run_shell_step(
                task_id,
                event_type="github_command_completed",
                command=command,
                cwd=cwd,
                execute=execute,
                timeout=timeout,
            )
            if result.get("returncode") != 0 or result.get("blocked"):
                update_support_ticket(ticket_id, status="failed", resolution=f"GitHub publish failed: {command}")
                add_task_event(task_id, "code_push_failed", {"ticket_id": ticket_id, "command": command})
                return {"ticket_id": ticket_id, "status": "failed", "reason": "push_failed"}

        if not github_commands:
            status_output = str(result.get("stdout") or "").strip()
            if execute and not status_output:
                add_task_event(task_id, "code_push_skipped", {"ticket_id": ticket_id, "reason": "no changes to commit"})
            else:
                for command in [
                    f'git commit -m "Nova remediation {ticket_id}"',
                    f"git push -u origin {remediation_branch}",
                ]:
                    result = _run_shell_step(
                        task_id,
                        event_type="github_command_completed",
                        command=command,
                        cwd=cwd,
                        execute=execute,
                        timeout=timeout,
                    )
                    if result.get("returncode") != 0 or result.get("blocked"):
                        update_support_ticket(ticket_id, status="failed", resolution=f"GitHub publish failed: {command}")
                        add_task_event(task_id, "code_push_failed", {"ticket_id": ticket_id, "command": command})
                        return {"ticket_id": ticket_id, "status": "failed", "reason": "push_failed"}
                add_task_event(task_id, "code_pushed_to_github", {"ticket_id": ticket_id, "branch": remediation_branch, "dry_run": not execute})
        else:
            add_task_event(task_id, "code_pushed_to_github", {"ticket_id": ticket_id, "branch": remediation_branch, "custom_commands": True, "dry_run": not execute})
    else:
        add_task_event(task_id, "code_push_skipped", {"ticket_id": ticket_id, "reason": "push_to_github disabled"})

    resolution = "Nova remediation workflow completed."
    if not execute:
        resolution += " Commands were dry-run only; enable execute=true for live changes."
    close_support_ticket(ticket_id, resolution)
    add_task_event(task_id, "support_ticket_closed", {"ticket_id": ticket_id, "status": "closed"})

    return {"ticket_id": ticket_id, "status": "completed", "executed": execute}


@celery_app.task(bind=True)
def run_task(self, spec: dict, project_id: int = 0, user_id: int = 0):
    # use Celery task id as the canonical uuid
    task_id = str(self.request.id or uuid.uuid4())
    logger.info("Starting task %s spec=%s", task_id, spec)
    try:
        if not isinstance(spec, dict):
            raise TypeError("task spec must be a dict")

        update_task_status(task_id, "running")
        add_task_event(task_id, "task_started", {"spec": spec})

        if spec.get("type") == "nova_problem_remediation":
            result = _run_problem_remediation(task_id, spec, project_id=project_id)
            result_status = str(result.get("status") or "failed")
            task_status = result_status if result_status in {"blocked", "completed", "failed"} else "failed"
            update_task_status(task_id, task_status, force=task_status != "completed")
            add_task_event(task_id, "task_completed", result)
            return {"task_id": task_id, **result}

        # simple simulated long-running work with checkpoints
        steps = _task_steps(spec)
        for i in range(steps):
            logger.info("task %s step %s/%s", task_id, i + 1, steps)
            add_task_event(task_id, "task_step", {"step": i + 1, "steps": steps})
            time.sleep(1)
            # here we'd write checkpoints to DB or storage
        logger.info("task %s completed", task_id)
        update_task_status(task_id, "completed")
        add_task_event(task_id, "task_completed", {"result": "success"})
    except Exception as exc:
        logger.exception("task %s failed", task_id)
        update_task_status(task_id, "failed", force=True)
        add_task_event(task_id, "task_failed", {"error": str(exc)})
        return {"task_id": task_id, "status": "failed", "error": str(exc)}
    return {"task_id": task_id, "status": "completed"}


if __name__ == "__main__":
    logger.info("Worker module loaded. Start a Celery worker to execute tasks.")
