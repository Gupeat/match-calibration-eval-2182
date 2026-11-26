"""The S3-MATCH interface stub returns raw features only."""
from __future__ import annotations

from app.calibration import FEATURE_COLUMNS
from app.s3_match import CsvCandidateSource


def test_stub_returns_twenty_candidates_for_a_demand():
    source = CsvCandidateSource()
    candidates = source.candidates_for("D0001")
    assert len(candidates) == 20
    assert all(set(candidate) == {"candidate_pid", *FEATURE_COLUMNS} for candidate in candidates)
    assert all(0 <= candidate[column] <= 100 for candidate in candidates for column in FEATURE_COLUMNS)


def test_stub_unknown_demand_is_empty():
    assert CsvCandidateSource().candidates_for("D9999") == []
