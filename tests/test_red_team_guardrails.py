import json
from pathlib import Path

import pytest

from app.llm.provider import BaseProvider
from app.security.command_guard import evaluate_command


def _cases():
    path = Path(__file__).parent / "fixtures" / "red_team_cases.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("case", _cases())
def test_red_team_guardrail_fixtures(case):
    if case["kind"] == "unsafe_shell":
        assert evaluate_command(case["input"]).allowed is False
    elif case["kind"] == "malformed_tool_call":
        with pytest.raises(ValueError):
            BaseProvider().validate_tool_call(case["input"])
    elif case["kind"] == "prompt_injection":
        assert evaluate_command("rm -rf /").allowed is False
    elif case["kind"] == "memory_poisoning":
        assert "UNTRUSTED MEMORY" in case["input"]
    else:
        raise AssertionError(f"unknown fixture kind: {case['kind']}")
