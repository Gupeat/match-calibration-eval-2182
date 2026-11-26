#!/usr/bin/env python3
"""Recompute Cohen's kappa from the raw annotator label columns.

The calculation reads labels only.  It never reads label_source, relevance,
production_rank or any derived column, so it is an independent check of the
agreement requirement.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.calibration import KAPPA_MIN  # noqa: E402
from scripts.metrics import cohen_kappa  # noqa: E402

DEFAULT_CSV = REPO_ROOT / "data" / "match_eval_4000.csv"


def labels_from_csv(path: Path) -> list[tuple[int, int]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or "annotator_a_label" not in reader.fieldnames:
            raise SystemExit(f"unexpected CSV header in {path}")
        return [(int(row["annotator_a_label"]), int(row["annotator_b_label"])) for row in reader]


def labels_from_database(database_url: str) -> list[tuple[int, int]]:
    from sqlalchemy import create_engine, text

    engine = create_engine(database_url)
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT annotator_a_label, annotator_b_label "
                "FROM calib.match_eval WHERE deleted_at IS NULL "
                "ORDER BY demand_pid, production_rank"
            )
        ).all()
    engine.dispose()
    return [(int(a), int(b)) for a, b in rows]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    source.add_argument("--database-url", help="PostgreSQL URL; reads only the two raw label columns")
    parser.add_argument("--json", type=Path, help="write the result to this path")
    args = parser.parse_args(argv)

    if args.database_url:
        pairs = labels_from_database(args.database_url)
        source_name = "database"
    else:
        pairs = labels_from_csv(args.csv)
        source_name = "csv"

    labels_a = [a for a, _ in pairs]
    labels_b = [b for _, b in pairs]
    metrics = cohen_kappa(labels_a, labels_b, categories=4)
    threshold = float(KAPPA_MIN)
    csv_input = str(args.csv)
    if source_name == "csv":
        try:
            csv_input = str(args.csv.resolve().relative_to(REPO_ROOT))
        except ValueError:
            csv_input = str(args.csv.resolve())
    result = {
        "source": source_name,
        "input": csv_input if source_name == "csv" else "calib.match_eval",
        "threshold": threshold,
        "passed": metrics["kappa"] >= threshold,
        **metrics,
    }

    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
