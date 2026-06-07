from typing import Any, Dict, List

from ..config import settings
from ..security.command_guard import evaluate_command
from ..security.redaction import redact


def requires_approval(tool_name: str, args: List[Any], kwargs: Dict[str, Any]) -> bool:
    if settings.allow_destructive:
        return False
    if tool_name == "write_file":
        dry_run = bool(kwargs.get("dry_run", args[2] if len(args) > 2 else True))
        return not dry_run
    if tool_name == "run_shell":
        dry_run = bool(kwargs.get("dry_run", True))
        cmd = str(kwargs.get("cmd", args[0] if args else ""))
        decision = evaluate_command(cmd)
        return (not dry_run) or decision.requires_approval
    return False


def redact_output(output: Any) -> Any:
    return redact(output)
