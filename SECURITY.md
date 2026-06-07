# Security Model

Nova is a local development harness, not a complete OS sandbox. The Python
boundary defaults to safe behavior and records tool attempts, but production use
still needs OS, container, VM, or account-level sandboxing. Do not expose the API
directly to untrusted networks.

## Tool Risk Levels

- Low risk: read-only tools such as `list_files`, `read_file`, `search_memory`,
  and `list_memory`.
- Medium risk: state-changing tools such as `write_file` and `save_memory`.
- High risk: shell execution through `run_shell`.

The registry validates known keyword arguments for every tool. Unknown tools,
malformed arguments, extra high-risk arguments, blocked commands, and approval
failures are rejected before execution.

## Approval Behavior

Filesystem writes and shell execution are dry-run by default. Real filesystem
writes require `approval=true`. Real shell execution requires `approval=true`.
Hard-blocked shell commands stay blocked even when approval is true.

## Shell Execution

Shell commands are parsed into argv and executed with `subprocess.run(...,
shell=False)`. The runner uses a constrained working directory and a reduced
environment. It returns a structured result containing stdout, stderr,
returncode, timeout state, block state, reason, risk, and duration.

The command guard blocks destructive, privilege-changing, dynamic-expression,
encoded PowerShell, and download-to-shell patterns. Shell metacharacters and
interpreter launches are treated as high risk and require approval for real
execution.

## Filesystem Containment

Filesystem tools resolve both the configured root and requested paths with
`Path.resolve()` and require the target to be inside the root with
`relative_to()`. This blocks `..` escapes, absolute path escapes, sibling-prefix
escapes, symlink escapes when the OS reports them, and parent-directory creation
outside the root.

Configure the root with `TOOL_ALLOWED_ROOT`. Configure read/write size limits
with `TOOL_MAX_FILE_BYTES`.

## Redaction And Audit

Redaction is centralized in `app.security.redaction`. API keys, bearer tokens,
authorization headers, common secret environment keys, credentialed database
URLs, passwords, and private key blocks are redacted from API responses, tool
outputs, audit rows, tool-call rows, and ordinary tool logging paths.

Every registry-mediated tool attempt writes a `tool_audits` row with timestamp,
project id when provided, tool name, approval flag, decision, risk, reason,
redacted args, redacted result summary, and success/failure/blocked status.

## Safe Local Tests

Run the full gate after security changes:

```powershell
python -m ruff check .
python -m mypy app
python -m pytest -q
```

Keep `DRY_RUN=true` unless a test explicitly constrains the tool root and passes
approval for a real operation.

## Reporting Vulnerabilities

Do not file public issues containing secrets, exploit payloads against private
systems, or sensitive local paths. Report privately to the repository owner or
maintainer, include the affected boundary, reproduction steps, and whether the
issue requires real shell/file execution or only dry-run behavior.
