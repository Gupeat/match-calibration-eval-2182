"""Recompute score and rank from raw feature columns using an explicit budget."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import text

from app.calibration import FEATURE_COLUMNS, WEIGHTS


def _rows(conn):
    result = conn.execute(
        text(
            "SELECT demand_pid, candidate_pid, "
            + ", ".join(FEATURE_COLUMNS)
            + ", production_score, production_rank FROM calib.match_eval "
            "WHERE deleted_at IS NULL ORDER BY demand_pid, production_rank"
        )
    )
    return [dict(row) for row in result.mappings()]


def test_weights_sum_to_one():
    assert sum(WEIGHTS.values(), Decimal("0")) == Decimal("1.00")
    assert set(WEIGHTS) == set(FEATURE_COLUMNS)


def test_score_is_weighted_sum(conn):
    rows = _rows(conn)
    assert len(rows) == 4000
    for row in rows:
        expected = sum(
            (Decimal(str(row[column])) * WEIGHTS[column] for column in FEATURE_COLUMNS),
            Decimal("0.0000"),
        ).quantize(Decimal("0.0001"))
        assert row["production_score"] == expected


def test_rank_is_per_demand_and_uses_candidate_tiebreak(conn):
    grouped = defaultdict(list)
    for row in _rows(conn):
        grouped[row["demand_pid"]].append(row)
    assert len(grouped) == 200
    for demand, rows in grouped.items():
        expected = sorted(
            rows,
            key=lambda row: (
                -sum(
                    (Decimal(str(row[column])) * WEIGHTS[column] for column in FEATURE_COLUMNS),
                    Decimal("0"),
                ),
                row["candidate_pid"],
            ),
        )
        assert [row["production_rank"] for row in expected] == list(range(1, 21)), demand
