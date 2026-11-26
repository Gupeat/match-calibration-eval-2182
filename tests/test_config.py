"""Configuration must come from the environment and must fail closed."""
from __future__ import annotations

import pytest

from app.config import database_url


def test_missing_database_url_raises(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        database_url()


def test_database_url_is_read_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg2://example/db")
    assert database_url() == "postgresql+psycopg2://example/db"
