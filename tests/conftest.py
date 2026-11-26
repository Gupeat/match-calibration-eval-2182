"""Test fixtures: prefer an explicit TEST_DATABASE_URL, else a temporary PG16."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine

from scripts.pg_runtime import run_migrations, temporary_postgres


@pytest.fixture(scope="session")
def database_url():
    external = os.environ.get("TEST_DATABASE_URL")
    if external:
        yield external
        return
    with temporary_postgres() as url:
        run_migrations(url)
        yield url


@pytest.fixture(scope="session")
def engine(database_url):
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture()
def conn(engine):
    with engine.connect() as connection:
        yield connection
