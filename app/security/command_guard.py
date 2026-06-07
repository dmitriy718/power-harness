import os
import re
import shlex
from dataclasses import dataclass
from typing import Literal

Risk = Literal["low", "medium", "high", "blocked"]

SHELL_METACHAR_RE = re.compile(r"(\|\||&&|[;|`<>]|\$\(|\n|\r|<<|>>)")
ENCODED_POWERSHELL_RE = re.compile(r"(?i)(powershell|pwsh)(\.exe)?\b.*\s-(enc|encodedcommand)\b")

DESTRUCTIVE_COMMANDS = {
    "rm",
    "rmdir",
    "del",
    "erase",
    "remove-item",
    "shutdown",
    "reboot",
    "stop-computer",
    "format",
    "diskpart",
    "mkfs",
    "dd",
    "sudo",
    "su",
    "set-executionpolicy",
}

SCRIPT_EXEC_COMMANDS = {"iex", "invoke-expression", "start-process"}
SHELL_INTERPRETERS = {"powershell", "pwsh", "cmd"}


@dataclass(frozen=True)
class CommandDecision:
    allowed: bool
    reason: str
    risk: Risk
    requires_approval: bool
    argv: list[str]
    normalized_command: str


def _split_command(command: str, platform: str) -> list[str]:
    try:
        parts = shlex.split(command, posix=platform != "windows")
        if platform == "windows":
            return [part.strip('"') for part in parts]
        return parts
    except ValueError:
        return []


def _basename(program: str) -> str:
    base = os.path.basename(program).lower()
    return base[:-4] if base.endswith(".exe") else base


def _has_recursive_force(argv: list[str]) -> bool:
    flags = {item.lower() for item in argv[1:] if item.startswith("-") or item.startswith("/")}
    joined = " ".join(flags)
    return any(flag in flags for flag in {"-rf", "-fr", "/s", "/q"}) or (
        "-r" in joined and "-f" in joined
    )


def _looks_like_pipe_to_shell(command: str) -> bool:
    lower = command.lower()
    return any(
        pattern in lower
        for pattern in ("curl", "wget", "iwr", "invoke-webrequest")
    ) and any(pattern in lower for pattern in ("|sh", "| sh", "|bash", "| bash", "|iex", "| iex"))


def _payload_tokens(argv: list[str]) -> set[str]:
    payload = " ".join(argv[1:]).lower()
    return {token for token in re.split(r"[^a-z0-9_.-]+", payload) if token}


def _contains_hard_blocked_payload(argv: list[str]) -> bool:
    tokens = _payload_tokens(argv)
    if tokens & DESTRUCTIVE_COMMANDS:
        return True
    if tokens & SCRIPT_EXEC_COMMANDS:
        return True
    payload = " ".join(argv[1:]).lower()
    return "encodedcommand" in payload or "-enc" in tokens


def evaluate_command(command: str, platform: str | None = None) -> CommandDecision:
    platform_name = (platform or ("windows" if os.name == "nt" else "posix")).lower()
    normalized = " ".join(command.strip().split())
    argv = _split_command(command, platform_name)

    if not normalized:
        return CommandDecision(False, "empty command", "blocked", False, argv, normalized)

    if not argv:
        return CommandDecision(False, "unable to parse command", "blocked", False, argv, normalized)

    if ENCODED_POWERSHELL_RE.search(command):
        return CommandDecision(False, "encoded PowerShell is blocked", "blocked", False, argv, normalized)

    if _looks_like_pipe_to_shell(command):
        return CommandDecision(False, "download-to-shell execution is blocked", "blocked", False, argv, normalized)

    program = _basename(argv[0])
    lower_argv = [item.lower() for item in argv]

    if program in SCRIPT_EXEC_COMMANDS or any(item in SCRIPT_EXEC_COMMANDS for item in lower_argv):
        return CommandDecision(False, "dynamic shell expression execution is blocked", "blocked", False, argv, normalized)

    if program in DESTRUCTIVE_COMMANDS:
        if program in {"rm", "rmdir", "del", "erase", "remove-item"}:
            return CommandDecision(False, "destructive filesystem command is blocked", "blocked", False, argv, normalized)
        else:
            return CommandDecision(False, f"{program} is blocked", "blocked", False, argv, normalized)

    if program in {"chmod", "chown"} and _has_recursive_force(argv):
        return CommandDecision(False, "broad recursive permission changes are blocked", "blocked", False, argv, normalized)

    if SHELL_METACHAR_RE.search(command):
        return CommandDecision(True, "shell metacharacters require approval", "high", True, argv, normalized)

    if program in SHELL_INTERPRETERS:
        if _contains_hard_blocked_payload(argv):
            return CommandDecision(False, "shell interpreter payload is blocked", "blocked", False, argv, normalized)
        return CommandDecision(True, "shell interpreter requires approval", "high", True, argv, normalized)

    return CommandDecision(True, "command allowed", "low", False, argv, normalized)


def is_command_safe(cmd: str, allowed_paths: list[str] | None = None) -> bool:
    return evaluate_command(cmd).allowed
