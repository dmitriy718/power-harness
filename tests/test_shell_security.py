import sys

from app.tools.shell import run_shell


def test_shell_dry_run_does_not_execute(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))
    target = tmp_path / "created.txt"

    result = run_shell(f"echo hello > {target}", dry_run=True)

    assert result["dry_run"] is True
    assert target.exists() is False


def test_shell_real_echo_works(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))

    result = run_shell("echo hello", dry_run=False, approval=True)

    assert result["returncode"] == 0
    assert result["stdout"] == "hello\n"
    assert result["blocked"] is False


def test_shell_command_not_found_returns_structured_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))

    result = run_shell("definitely-not-a-real-command-xyz", dry_run=False, approval=True)

    assert result["returncode"] == 127
    assert result["reason"] == "command not found"
    assert result["blocked"] is False


def test_shell_timeout_returns_structured_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))
    command = f"{sys.executable} -c \"import time; time.sleep(2)\""

    result = run_shell(command, timeout=1, dry_run=False, approval=True)

    assert result["returncode"] == 124
    assert result["timed_out"] is True


def test_shell_dangerous_command_blocked_without_approval():
    result = run_shell("rm -rf /", dry_run=False, approval=False)

    assert result["blocked"] is True
    assert result["risk"] == "blocked"


def test_shell_approval_does_not_override_hard_block():
    result = run_shell("powershell -EncodedCommand SQBFAFgA", dry_run=False, approval=True)

    assert result["blocked"] is True
    assert result["risk"] == "blocked"


def test_shell_real_execution_cwd_is_constrained(tmp_path, monkeypatch):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(root))

    result = run_shell("echo hello", dry_run=False, approval=True, cwd=str(outside))

    assert result["returncode"] == 1
    assert result["reason"] == "execution failed" or result["reason"] == "invalid cwd"


def test_shell_safe_environment_redacts_secret_output(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_ALLOWED_ROOT", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    command = "echo Bearer sk-secret"

    result = run_shell(command, dry_run=False, approval=True)

    assert "sk-secret" not in result["stdout"]
    assert "[REDACTED]" in result["stdout"]
