"""Configuration is read from environment variables only."""
from __future__ import annotations

import os


def database_url() -> str:
    """Return the SQLAlchemy URL; there is no fallback or embedded credential."""
    value = os.environ.get("DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError(
            "DATABASE_URL is required, e.g. "
            "postgresql+psycopg2://postgres@127.0.0.1:5432/postgres"
        )
    return value
