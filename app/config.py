import os
from dataclasses import dataclass
from typing import Optional

from dotenv import load_dotenv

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


def load_settings() -> Settings:
    return Settings()


settings = load_settings()
