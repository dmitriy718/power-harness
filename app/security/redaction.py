import json
import re
from typing import Any

REDACTED = "[REDACTED]"

SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|authorization|bearer|token|secret|password|database_url)",
    re.IGNORECASE,
)

SENSITIVE_PATTERNS = [
    re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/=]+", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9._-]+\b"),
    re.compile(r"(?i)(api[_-]?key|token|secret|password)=([^&\s]+)"),
    re.compile(r"(?i)(OPENAI|OPENROUTER|OLLAMA|CUSTOM)_[A-Z0-9_]*(KEY|TOKEN|SECRET)=\S+"),
    re.compile(r"(?i)(DATABASE_URL=)[^\s]+:[^@\s]+@[^\s]+"),
    re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^:/\s@]+):([^@\s/]+)@"),
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        re.DOTALL,
    ),
]


def redact_text(text: str) -> str:
    redacted = text
    for pattern in SENSITIVE_PATTERNS:
        if "DATABASE_URL" in pattern.pattern:
            redacted = pattern.sub(r"\1" + REDACTED, redacted)
        elif "://" in pattern.pattern:
            redacted = pattern.sub(lambda match: f"{match.group(1)}{REDACTED}@", redacted)
        elif "api" in pattern.pattern.lower() and "([^&\\s]+)" in pattern.pattern:
            redacted = pattern.sub(lambda match: f"{match.group(1)}={REDACTED}", redacted)
        else:
            redacted = pattern.sub(REDACTED, redacted)
    return redacted


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        output: dict[Any, Any] = {}
        for key, item in value.items():
            if SECRET_KEY_RE.search(str(key)):
                output[key] = REDACTED
            else:
                output[key] = redact(item)
        return output
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item) for item in value)
    return value


def redacted_json(value: Any) -> str:
    return json.dumps(redact(value), sort_keys=True, separators=(",", ":"), default=str)
