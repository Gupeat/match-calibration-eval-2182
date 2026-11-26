"""Schema and row-count checks against the real migrated PostgreSQL database."""
from __future__ import annotations

from collections import Counter

from sqlalchemy import text

from app.calibration import EXPECTED_DEMANDS, EXPECTED_ROWS, FEATURE_COLUMNS, PAIRS_PER_DEMAND
from scripts.validate_eval import STANDARD_COLUMNS, validate_connection


def test_full_validator_passes(conn):
    result = validate_connection(conn)
    assert result["status"] == "PASS", result["failed_checks"]
    assert result["metrics"]["rows"] == EXPECTED_ROWS
    assert result["metrics"]["demands"] == EXPECTED_DEMANDS
    assert result["metrics"]["pairs_per_demand"] == {PAIRS_PER_DEMAND: EXPECTED_DEMANDS}
    assert result["metrics"]["kappa"] >= 0.60


def test_postgresql_version_and_revision(conn):
    version = conn.execute(text("SHOW server_version")).scalar_one()
    revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert str(version).startswith("16.")
    assert revision == "0001_match_eval"


def test_table_columns_and_standard_columns(conn):
    columns = {
        row[0]: row[1]
        for row in conn.execute(
            text(
                "SELECT column_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'calib' AND table_name = 'match_eval'"
            )
        ).all()
    }
    for column in STANDARD_COLUMNS:
        assert column in columns
    assert columns["deleted_at"] == "YES"
    for column in FEATURE_COLUMNS:
        assert column in columns
    assert len([c for c in columns if c in FEATURE_COLUMNS]) == 9


def test_constraints_exist(conn):
    constraints = {
        row[0]
        for row in conn.execute(
            text("SELECT conname FROM pg_constraint WHERE conrelid = 'calib.match_eval'::regclass")
        ).all()
    }
    assert "uq_match_eval_pair" in constraints
    assert "uq_match_eval_demand_rank" in constraints
    assert "ck_match_eval_features_range" in constraints
    assert "ck_match_eval_adjudication" in constraints


def test_row_and_demand_counts(conn):
    rows = conn.execute(text("SELECT count(*) FROM calib.match_eval WHERE deleted_at IS NULL")).scalar_one()
    demands = conn.execute(text("SELECT count(DISTINCT demand_pid) FROM calib.match_eval WHERE deleted_at IS NULL")).scalar_one()
    per_demand = conn.execute(
        text(
            "SELECT count(*) FROM calib.match_eval WHERE deleted_at IS NULL "
            "GROUP BY demand_pid"
        )
    ).scalars().all()
    assert rows == EXPECTED_ROWS == 4000
    assert demands == EXPECTED_DEMANDS == 200
    assert Counter(per_demand) == {PAIRS_PER_DEMAND: EXPECTED_DEMANDS}


def test_six_feature_columns_are_not_null(conn):
    nulls = conn.execute(
        text(
            "SELECT count(*) FROM calib.match_eval WHERE "
            + " OR ".join(f"{column} IS NULL" for column in FEATURE_COLUMNS)
        )
    ).scalar_one()
    assert nulls == 0
