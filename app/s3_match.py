"""Interface stub for the S3-MATCH dependency.

The evaluation set does not call a live matching service.  The production
integration point is the CandidateSource protocol: an adapter returns the
candidate pid plus the nine raw feature values for one demand card.  Scores and
ranks are then recomputed by app.calibration, never supplied by the adapter.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Protocol

from app.calibration import FEATURE_COLUMNS

DEFAULT_EVAL_CSV = Path(__file__).resolve().parents[1] / "data" / "match_eval_4000.csv"


class CandidateSource(Protocol):
    def candidates_for(self, demand_pid: str) -> list[dict[str, object]]:
        """Return [{'candidate_pid': str, <nine feature columns>: float}, ...]."""


class CsvCandidateSource:
    """Mock S3-MATCH source backed by the fictional evaluation CSV."""

    def __init__(self, csv_path: Path = DEFAULT_EVAL_CSV) -> None:
        self._by_demand: dict[str, list[dict[str, object]]] = {}
        with Path(csv_path).open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                self._by_demand.setdefault(row["demand_pid"], []).append(
                    {
                        "candidate_pid": row["candidate_pid"],
                        **{column: float(row[column]) for column in FEATURE_COLUMNS},
                    }
                )

    def candidates_for(self, demand_pid: str) -> list[dict[str, object]]:
        return list(self._by_demand.get(demand_pid, []))
