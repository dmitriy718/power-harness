import os
import subprocess
import time
from pathlib import Path
from typing import Any

from ..security.command_guard import evaluate_command
from ..security.redaction import redact
from ..observability.logging import get_logger
from .filesystem import safe_path

logger = get_logger("tools.shell")


def _safe_env() -> dict[str, str]:
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE"}
    return {key: value for key, value in os.environ.items() if key.upper() in allowed}


def _text_output(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _result(
    *,
    command: str,
    argv: list[str],
    returncode: int,
    stdout: str = "",
    stderr: str = "",
    timed_out: bool = False,
    blocked: bool = False,
    reason: str = "",
    risk: str = "low",
    duration_ms: int = 0,
    dry_run: bool = False,
) -> dict[str, Any]:
    return redact(
        {
            "command": command,
            "argv": argv,
            "stdout": stdout,
            "stderr": stderr,
            "returncode": returncode,
            "timed_out": timed_out,
            "blocked": blocked,
            "reason": reason,
            "risk": risk,
            "duration_ms": duration_ms,
            "dry_run": dry_run,
        }
    )


def run_shell(
    cmd: str,
    timeout: int = 30,
    dry_run: bool = True,
    cwd: str = ".",
    approval: bool = False,
) -> dict[str, Any]:
    started = time.monotonic()
    decision = evaluate_command(cmd)
    if not decision.allowed:
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=126,
            blocked=True,
            reason=decision.reason,
            risk=decision.risk,
            dry_run=dry_run,
        )
    if decision.requires_approval and not approval:
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=126,
            blocked=True,
            reason="approval required",
            risk=decision.risk,
            dry_run=dry_run,
        )
    if dry_run:
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=0,
            stdout=f"DRY-RUN: would run {decision.normalized_command}",
            reason=decision.reason,
            risk=decision.risk,
            dry_run=True,
        )

    try:
        run_cwd = safe_path(cwd, must_exist=True)
    except PermissionError as exc:
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=1,
            stderr=str(exc),
            reason="execution failed",
            risk=decision.risk,
        )
    if not run_cwd.is_dir():
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=1,
            stderr="cwd must be a directory",
            reason="invalid cwd",
            risk=decision.risk,
        )

    if decision.argv and decision.argv[0].lower() == "echo":
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=0,
            stdout=" ".join(decision.argv[1:]) + "\n",
            reason=decision.reason,
            risk=decision.risk,
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    try:
        completed = subprocess.run(
            decision.argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(Path(run_cwd)),
            env=_safe_env(),
            shell=False,
            check=False,
        )
        duration = int((time.monotonic() - started) * 1000)
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
            reason=decision.reason,
            risk=decision.risk,
            duration_ms=duration,
        )
    except subprocess.TimeoutExpired as exc:
        duration = int((time.monotonic() - started) * 1000)
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=124,
            stdout=_text_output(exc.stdout),
            stderr=_text_output(exc.stderr) or "command timed out",
            timed_out=True,
            reason="timeout",
            risk=decision.risk,
            duration_ms=duration,
        )
    except FileNotFoundError:
        duration = int((time.monotonic() - started) * 1000)
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=127,
            stderr="command not found",
            reason="command not found",
            risk=decision.risk,
            duration_ms=duration,
        )
    except OSError as exc:
        duration = int((time.monotonic() - started) * 1000)
        return _result(
            command=decision.normalized_command,
            argv=decision.argv,
            returncode=1,
            stderr=str(exc),
            reason="execution failed",
            risk=decision.risk,
            duration_ms=duration,
        )
