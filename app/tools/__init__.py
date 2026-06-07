from .registry import registry
from .filesystem import list_files, read_file, write_file
from .memory_tools import save_memory, search_memory, list_memory
from .shell import run_shell
from .safety import requires_approval, redact_output

registry.register(
    "list_files",
    list_files,
    risk="low",
    allowed_kwargs={"path", "ext"},
    read_only=True,
)
registry.register(
    "read_file",
    read_file,
    risk="low",
    allowed_kwargs={"path"},
    read_only=True,
)
registry.register(
    "write_file",
    write_file,
    risk="medium",
    allowed_kwargs={"path", "content", "dry_run"},
)
registry.register(
    "save_memory",
    save_memory,
    risk="medium",
    allowed_kwargs={"project_id", "kind", "content", "source"},
)
registry.register(
    "search_memory",
    search_memory,
    risk="low",
    allowed_kwargs={"q", "limit"},
    read_only=True,
)
registry.register(
    "list_memory",
    list_memory,
    risk="low",
    allowed_kwargs={"project_id"},
    read_only=True,
)
registry.register(
    "run_shell",
    run_shell,
    risk="high",
    allowed_kwargs={"cmd", "timeout", "dry_run", "cwd"},
)

__all__ = [
    "registry",
    "list_files",
    "read_file",
    "write_file",
    "save_memory",
    "search_memory",
    "list_memory",
    "run_shell",
    "requires_approval",
    "redact_output",
]
