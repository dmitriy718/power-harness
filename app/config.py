import os
from dataclasses import dataclass, field
from typing import Optional

from dotenv import load_dotenv

if os.getenv("NOVA_SKIP_DOTENV", "").lower() not in {"1", "true", "yes", "on"}:
    load_dotenv(override=False)


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return int(value)


def _csv_env(name: str, default: str = "") -> list[str]:
    value = os.getenv(name, default)
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    provider: str = os.getenv("PROVIDER", "ollama")
    ollama_base_url: Optional[str] = os.getenv("OLLAMA_BASE_URL")
    ollama_model: Optional[str] = os.getenv("OLLAMA_MODEL")
    openai_api_key: Optional[str] = os.getenv("OPENAI_API_KEY")
    openai_model: Optional[str] = os.getenv("OPENAI_MODEL")
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    openrouter_base_url: str = os.getenv(
        "OPENROUTER_BASE_URL",
        os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
    )
    custom_base_url: Optional[str] = os.getenv("CUSTOM_BASE_URL")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./data/nova_agent.db")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    qdrant_url: str = os.getenv("QDRANT_URL", "")
    vector_dim: int = _int_env("VECTOR_DIM", 128)
    vector_metric: str = os.getenv("VECTOR_METRIC", "cosine")
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = _int_env("PORT", 8080)
    allow_destructive: bool = _bool_env("ALLOW_DESTRUCTIVE", False)
    dry_run: bool = _bool_env("DRY_RUN", True)
    require_redis: bool = _bool_env("REQUIRE_REDIS", False)
    require_qdrant: bool = _bool_env("REQUIRE_QDRANT", False)
    tool_allowed_root: str = os.getenv("TOOL_ALLOWED_ROOT", ".")
    tool_max_file_bytes: int = _int_env("TOOL_MAX_FILE_BYTES", 1024 * 1024)
    remediation_execute: bool = _bool_env("NOVA_REMEDIATION_EXECUTE", not _bool_env("DRY_RUN", True))
    remediation_push_to_github: bool = _bool_env("NOVA_REMEDIATION_PUSH_TO_GITHUB", False)
    remediation_command_timeout: int = _int_env("NOVA_REMEDIATION_COMMAND_TIMEOUT", 120)
    remediation_default_cwd: str = os.getenv("NOVA_REMEDIATION_DEFAULT_CWD", ".")
    model_auto_repair_enabled: bool = _bool_env("NOVA_MODEL_AUTO_REPAIR_ENABLED", False)
    github_monitor_enabled: bool = _bool_env("NOVA_GITHUB_MONITOR_ENABLED", False)
    github_monitor_repos: list[str] = field(default_factory=list)
    github_monitor_interval_seconds: int = _int_env("NOVA_GITHUB_MONITOR_INTERVAL_SECONDS", 600)
    github_monitor_lookback_runs: int = _int_env("NOVA_GITHUB_MONITOR_LOOKBACK_RUNS", 20)
    github_monitor_project_id: int = _int_env("NOVA_GITHUB_MONITOR_PROJECT_ID", 1)
    github_monitor_user_id: int = _int_env("NOVA_GITHUB_MONITOR_USER_ID", 1)
    github_monitor_cwd: str = os.getenv("NOVA_GITHUB_MONITOR_CWD", ".")
    github_monitor_implementation_commands: list[str] = field(default_factory=list)
    github_monitor_verification_commands: list[str] = field(default_factory=list)
    repair_command: str = os.getenv("NOVA_REPAIR_COMMAND", "")
    github_token: Optional[str] = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")

    def __post_init__(self) -> None:
        object.__setattr__(self, "github_monitor_repos", _csv_env("NOVA_GITHUB_MONITOR_REPOS"))
        object.__setattr__(
            self,
            "github_monitor_implementation_commands",
            _csv_env("NOVA_GITHUB_MONITOR_IMPLEMENTATION_COMMANDS"),
        )
        object.__setattr__(
            self,
            "github_monitor_verification_commands",
            _csv_env("NOVA_GITHUB_MONITOR_VERIFICATION_COMMANDS", "python -m pytest -q"),
        )


def load_settings() -> Settings:
    return Settings()


settings = load_settings()
