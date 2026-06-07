import importlib
from pathlib import Path


def test_settings_defaults_are_safe(monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("QDRANT_URL", raising=False)
    from app import config

    reloaded = importlib.reload(config)

    assert reloaded.settings.dry_run is True
    assert reloaded.settings.host == "127.0.0.1"
    assert reloaded.settings.vector_dim == 128
    assert reloaded.settings.vector_metric == "cosine"


def test_environment_takes_precedence(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "false")
    monkeypatch.setenv("VECTOR_DIM", "64")
    from app import config

    reloaded = importlib.reload(config)

    assert reloaded.settings.dry_run is False
    assert reloaded.settings.vector_dim == 64

    monkeypatch.setenv("DRY_RUN", "true")
    importlib.reload(config)


def test_env_example_is_not_ignored_by_gitignore():
    lines = Path(".gitignore").read_text(encoding="utf-8").splitlines()

    assert ".env.*" in lines
    assert "!.env.example" in lines
