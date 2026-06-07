import pytest

from app.llm.provider import BaseProvider, ProviderError


def test_dry_run_embedding_dimension_is_configurable(monkeypatch):
    monkeypatch.setenv("PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    provider = BaseProvider()
    vectors = provider.request_embeddings(["alpha"], "dry-run", dim=12)

    assert len(vectors) == 1
    assert len(vectors[0]) == 12


def test_dry_run_embeddings_differ_for_different_text(monkeypatch):
    monkeypatch.setenv("PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    provider = BaseProvider()
    first, second = provider.request_embeddings(["alpha", "beta"], "dry-run", dim=8)

    assert first != second


def test_dry_run_embeddings_handle_empty_text(monkeypatch):
    monkeypatch.setenv("PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    provider = BaseProvider()
    vectors = provider.request_embeddings([""], "dry-run", dim=8)

    assert len(vectors) == 1
    assert len(vectors[0]) == 8


def test_provider_reports_capabilities(monkeypatch):
    monkeypatch.setenv("PROVIDER", "openai")

    provider = BaseProvider()

    assert provider.capabilities()["chat"] is True
    assert provider.capabilities()["tool_calling"] is True
    assert provider.capabilities()["structured_output"] is True


def test_provider_valid_structured_tool_call_passes_validation():
    provider = BaseProvider()

    name, args, kwargs = provider.validate_tool_call(
        {"name": "write_file", "args": ["note.txt", "hello"], "kwargs": {"dry_run": True}}
    )

    assert name == "write_file"
    assert args == ["note.txt", "hello"]
    assert kwargs == {"dry_run": True}


def test_provider_invalid_tool_call_is_rejected_before_execution():
    provider = BaseProvider()

    with pytest.raises(ValueError, match="unexpected arguments"):
        provider.validate_tool_call(
            {"name": "run_shell", "args": ["echo hi"], "kwargs": {"shell": True}}
        )


def test_provider_error_redaction():
    error = ProviderError("OpenAI failed with Bearer sk-secret")

    assert "sk-secret" not in str(error)
