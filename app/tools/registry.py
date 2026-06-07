from dataclasses import dataclass
from typing import Any, Callable, Dict, Literal

from ..config import settings
from ..observability.logging import get_logger
from ..security.command_guard import evaluate_command
from ..security.redaction import redact
from ..storage.db import add_tool_audit

logger = get_logger("tools.registry")

Risk = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class ToolSpec:
    fn: Callable[..., Any]
    risk: Risk
    allowed_kwargs: set[str]
    read_only: bool = False


class ToolRegistry:
    def __init__(self):
        self.tools: Dict[str, Callable[..., Any]] = {}
        self.specs: Dict[str, ToolSpec] = {}

    def register(
        self,
        name: str,
        fn: Callable[..., Any],
        *,
        risk: Risk = "low",
        allowed_kwargs: set[str] | None = None,
        read_only: bool = False,
    ) -> None:
        logger.debug("Registering tool %s", name)
        kwargs = allowed_kwargs or set()
        self.tools[name] = fn
        self.specs[name] = ToolSpec(fn=fn, risk=risk, allowed_kwargs=kwargs, read_only=read_only)

    def _audit(
        self,
        *,
        name: str,
        approval: bool,
        decision: str,
        risk: str,
        reason: str,
        args: Any,
        result: Any,
        status: str,
        project_id: int | None,
        task_id: str | None,
    ) -> None:
        try:
            add_tool_audit(
                tool=name,
                approval=approval,
                decision=decision,
                risk=risk,
                reason=reason,
                args=args,
                result_summary=result,
                status=status,
                project_id=project_id,
                task_id=task_id,
            )
        except Exception:
            logger.exception("tool audit write failed")

    def _validate_kwargs(self, name: str, spec: ToolSpec, kwargs: dict[str, Any]) -> None:
        extra = set(kwargs) - spec.allowed_kwargs
        if extra:
            raise ValueError(f"unexpected arguments for {name}: {', '.join(sorted(extra))}")

    def tool_schema(self, name: str) -> dict[str, Any]:
        if name not in self.specs:
            raise KeyError(f"Tool {name} not found")
        spec = self.specs[name]
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "name": {"const": name},
                "args": {"type": "array"},
                "kwargs": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {key: {} for key in sorted(spec.allowed_kwargs)},
                },
            },
            "required": ["name"],
        }

    def validate_tool_call(self, call: dict[str, Any]) -> tuple[str, list[Any], dict[str, Any]]:
        name = call.get("name")
        if not isinstance(name, str):
            raise ValueError("tool call name must be a string")
        args = call.get("args", [])
        kwargs = call.get("kwargs", {})
        if not isinstance(args, list):
            raise ValueError("tool call args must be a list")
        if not isinstance(kwargs, dict):
            raise ValueError("tool call kwargs must be an object")
        if name not in self.specs:
            raise KeyError(f"Tool {name} not found")
        self._validate_kwargs(name, self.specs[name], kwargs)
        return name, args, kwargs

    def _enforce_approval(
        self,
        name: str,
        spec: ToolSpec,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        approval: bool,
    ) -> tuple[str, str, str]:
        if settings.allow_destructive:
            return "allowed", spec.risk, "destructive override enabled"

        if name == "run_shell":
            cmd = str(kwargs.get("cmd", args[0] if args else ""))
            decision = evaluate_command(cmd)
            if not decision.allowed:
                raise PermissionError(decision.reason)
            dry_run = bool(kwargs.get("dry_run", True))
            if not dry_run and not approval:
                raise PermissionError("Tool run_shell requires approval before execution")
            if decision.requires_approval and not (approval or dry_run):
                raise PermissionError(decision.reason)
            return "allowed", decision.risk, decision.reason

        if name == "write_file":
            dry_run = bool(kwargs.get("dry_run", args[2] if len(args) > 2 else True))
            if not dry_run and not approval:
                raise PermissionError("Tool write_file requires approval before execution")
            return "allowed", spec.risk, "write allowed" if approval else "dry-run write"

        return "allowed", spec.risk, "read-only tool" if spec.read_only else "tool allowed"

    def run(self, name: str, *args: Any, **kwargs: Any) -> Any:
        approval = bool(kwargs.pop("approval", False) or kwargs.pop("_approval", False))
        project_id = kwargs.pop("_project_id", None)
        task_id = kwargs.pop("_task_id", None)
        audit_args = {"args": args, "kwargs": kwargs}

        if name not in self.specs:
            self._audit(
                name=name,
                approval=approval,
                decision="blocked",
                risk="blocked",
                reason="unknown tool",
                args=audit_args,
                result={"error": "tool not found"},
                status="blocked",
                project_id=project_id,
                task_id=task_id,
            )
            raise KeyError(f"Tool {name} not found")

        spec = self.specs[name]
        try:
            self._validate_kwargs(name, spec, kwargs)
            decision, risk, reason = self._enforce_approval(name, spec, args, kwargs, approval)
        except (PermissionError, ValueError) as exc:
            self._audit(
                name=name,
                approval=approval,
                decision="blocked",
                risk="blocked",
                reason=str(exc),
                args=audit_args,
                result={"error": str(exc)},
                status="blocked",
                project_id=project_id,
                task_id=task_id,
            )
            raise

        logger.info("Running tool %s", name)
        try:
            if name == "run_shell":
                kwargs["approval"] = approval
            result = redact(spec.fn(*args, **kwargs))
        except Exception as exc:
            self._audit(
                name=name,
                approval=approval,
                decision=decision,
                risk=risk,
                reason=reason,
                args=audit_args,
                result={"error": str(exc)},
                status="failed",
                project_id=project_id,
                task_id=task_id,
            )
            raise

        status = "blocked" if isinstance(result, dict) and result.get("blocked") else "success"
        self._audit(
            name=name,
            approval=approval,
            decision=decision,
            risk=risk,
            reason=reason,
            args=audit_args,
            result=result,
            status=status,
            project_id=project_id,
            task_id=task_id,
        )
        return result


registry = ToolRegistry()
