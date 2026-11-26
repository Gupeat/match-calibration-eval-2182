"""Negative probes must make the validator fail and must roll back cleanly."""
from __future__ import annotations

from sqlalchemy import text

from scripts.negative_probe import run_negative_probes


def test_every_negative_probe_fails_validation(conn):
    transaction = conn.begin()
    try:
        result = run_negative_probes(conn)
    finally:
        transaction.rollback()
    assert result["pii_detector"]["passed"] is True
    assert all(case["passed"] for case in result["cases"]), result["cases"]
    assert len(result["cases"]) >= 6
    assert all(case["validator_status"] == "FAIL" for case in result["cases"])
    rows = conn.execute(text("SELECT count(*) FROM calib.match_eval")).scalar_one()
    assert rows == 4000
