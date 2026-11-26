"""Kappa must be recomputed from the two raw label columns, not read from a metric."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from app.calibration import KAPPA_MIN
from scripts.compute_kappa import labels_from_csv, labels_from_database
from scripts.metrics import cohen_kappa

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_kappa_from_csv_exceeds_threshold():
    pairs = labels_from_csv(REPO_ROOT / "data" / "match_eval_4000.csv")
    metrics = cohen_kappa([a for a, _ in pairs], [b for _, b in pairs])
    assert metrics["n"] == 4000
    assert metrics["kappa"] >= float(KAPPA_MIN)
    assert metrics["agreements"] + metrics["disagreements"] == metrics["n"]


def test_database_labels_match_csv(conn, database_url):
    csv_pairs = labels_from_csv(REPO_ROOT / "data" / "match_eval_4000.csv")
    db_pairs = labels_from_database(database_url)
    assert sorted(csv_pairs) == sorted(db_pairs)
    metrics = cohen_kappa([a for a, _ in db_pairs], [b for _, b in db_pairs])
    assert metrics["kappa"] >= float(KAPPA_MIN)


def test_kappa_cli_writes_result(tmp_path, database_url):
    output = tmp_path / "kappa.json"
    proc = subprocess.run(
        [
            sys.executable,
            "scripts/compute_kappa.py",
            "--database-url",
            database_url,
            "--json",
            str(output),
        ],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["source"] == "database"
    assert result["passed"] is True
    assert result["kappa"] >= float(KAPPA_MIN)
