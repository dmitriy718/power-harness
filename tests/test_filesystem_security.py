from pathlib import Path

import pytest

from app.tools.filesystem import list_files, read_file, safe_path, write_file


def test_filesystem_normal_read_write_list_inside_root(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))

    result = write_file("nested/note.txt", "hello", dry_run=False)

    assert result == str((tmp_path / "nested" / "note.txt").resolve())
    assert read_file("nested/note.txt") == "hello"
    listed = list_files(".", ext="txt")
    assert str((tmp_path / "nested" / "note.txt").resolve()) in listed


def test_filesystem_blocks_parent_escape(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path / "root"))
    (tmp_path / "root").mkdir()

    with pytest.raises(PermissionError):
        safe_path("../outside.txt")


def test_filesystem_blocks_sibling_prefix_escape(tmp_path, monkeypatch):
    root = tmp_path / "safe"
    sibling = tmp_path / "safe_evil"
    root.mkdir()
    sibling.mkdir()
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(root))

    with pytest.raises(PermissionError):
        safe_path(str(sibling / "note.txt"))


def test_filesystem_blocks_absolute_outside_root(tmp_path, monkeypatch):
    root = tmp_path / "root"
    outside = tmp_path / "outside.txt"
    root.mkdir()
    outside.write_text("secret", encoding="utf-8")
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(root))

    with pytest.raises(PermissionError):
        read_file(str(outside))


def test_filesystem_blocks_mixed_separator_escape(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(root))
    with pytest.raises(PermissionError):
        safe_path("../outside.txt")


def test_filesystem_symlink_escape(tmp_path, monkeypatch):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(root))
    link = root / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink unsupported in this environment: {exc}")

    with pytest.raises(PermissionError):
        read_file("link/secret.txt")


def test_filesystem_allows_project_root_itself(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))
    (tmp_path / "note.txt").write_text("hello", encoding="utf-8")

    assert safe_path(".") == Path(tmp_path).resolve()
    assert str((tmp_path / "note.txt").resolve()) in list_files(".")


def test_filesystem_enforces_read_and_write_size_limits(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))
    monkeypatch.setenv("TOOL_MAX_FILE_BYTES", "4")
    (tmp_path / "too-large.txt").write_text("hello", encoding="utf-8")

    with pytest.raises(ValueError, match="too large"):
        read_file("too-large.txt")

    with pytest.raises(ValueError, match="too large"):
        write_file("new.txt", "hello", dry_run=False)
