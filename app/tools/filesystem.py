import os
import tempfile
from pathlib import Path
from typing import List

ALLOWED_ROOT = Path.cwd()
DEFAULT_MAX_BYTES = 1024 * 1024


def _allowed_root() -> Path:
    configured = os.getenv("TOOL_ALLOWED_ROOT")
    root = Path(configured) if configured else ALLOWED_ROOT
    return root.resolve()


def _max_file_bytes() -> int:
    return int(os.getenv("TOOL_MAX_FILE_BYTES", str(DEFAULT_MAX_BYTES)))


def safe_path(path: str | os.PathLike[str], *, must_exist: bool = False) -> Path:
    root = _allowed_root()
    requested = Path(path)
    target = requested if requested.is_absolute() else root / requested
    try:
        resolved = target.resolve(strict=must_exist)
    except OSError as exc:
        raise PermissionError("invalid filesystem path") from exc

    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise PermissionError("path outside allowed root") from exc
    return resolved


def list_files(path: str = ".", ext: str = "*") -> List[str]:
    p = safe_path(path, must_exist=True)
    if not p.is_dir():
        raise ValueError("path must be a directory")
    pattern = "*" if ext in {"", "*"} else f"*.{ext.lstrip('*.')}"
    return [str(x) for x in p.rglob(pattern) if x.is_file()]


def read_file(path: str) -> str:
    p = safe_path(path, must_exist=True)
    if not p.is_file():
        raise ValueError("path must be a file")
    max_bytes = _max_file_bytes()
    if p.stat().st_size > max_bytes:
        raise ValueError("file is too large to read")
    return p.read_text(encoding="utf-8")


def write_file(path: str, content: str, dry_run: bool = True) -> str:
    p = safe_path(path)
    parent = safe_path(p.parent, must_exist=False)
    max_bytes = _max_file_bytes()
    if len(content.encode("utf-8")) > max_bytes:
        raise ValueError("file is too large to write")
    if dry_run:
        return f"DRY-RUN: would write {p}"

    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(parent),
        delete=False,
    ) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    try:
        os.replace(tmp_path, p)
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise
    return str(p)
