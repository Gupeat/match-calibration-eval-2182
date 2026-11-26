#!/usr/bin/env python3
"""Independent validator for the calibration evaluation set.

Every value below is recomputed from raw rows: the score from the nine
features, the rank from the recomputed scores, kappa from the two raw label
columns, and the record counts from the table.  The CSV is treated as a second,
independent copy of the expected rows and is compared column by column.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.calibration import (  # noqa: E402
    DATASET_VERSION,
    EVIDENCE_TEXT,
    EXPECTED_DEMANDS,
    EXPECTED_ROWS,
    FEATURE_COLUMNS,
    KAPPA_MIN,
    PAIRS_PER_DEMAND,
    score as calibration_score,
)
from scripts.check_feedback import NO_FEEDBACK  # noqa: E402
from scripts.generate_eval_set import (  # noqa: E402
    EVENTS_PATH,
    FEEDBACK_SUMMARY_PATH,
    build_payload,
)
from scripts.metrics import cohen_kappa  # noqa: E402
from scripts.scan_pii import DEFAULT_PATHS, scan_paths  # noqa: E402
from scripts.check_spec import check_spec  # noqa: E402

DEFAULT_CSV = REPO_ROOT / "data" / "match_eval_4000.csv"
README = REPO_ROOT / "README.md"
SPEC = REPO_ROOT / "docs" / "ANNOTATION-SPEC.md"

STANDARD_COLUMNS = (
    "id",
    "org_id",
    "site_id",
    "created_at",
    "created_by",
    "updated_at",
    "deleted_at",
)
CSV_COLUMNS = (
    "demand_pid",
    "candidate_pid",
    *FEATURE_COLUMNS,
    "production_score",
    "production_rank",
    "annotator_a_label",
    "annotator_b_label",
    "relevance",
    "label_source",
    "annotator_a_id",
    "annotator_b_id",
    "adjudicator_id",
    "adjudication_note",
    "dataset_version",
    "is_simulated",
)
EXPECTED_CONSTRAINTS = {
    "uq_match_eval_pair",
    "uq_match_eval_demand_rank",
    "ck_match_eval_features_range",
    "ck_match_eval_score_range",
    "ck_match_eval_rank_range",
    "ck_match_eval_annotator_labels",
    "ck_match_eval_relevance",
    "ck_match_eval_label_source",
    "ck_match_eval_adjudication",
    "ck_match_eval_simulated",
}


class CheckFailure(AssertionError):
    pass


def fail(message: str) -> None:
    raise CheckFailure(message)


def parse_csv_value(column: str, raw: str):
    if column in FEATURE_COLUMNS or column == "production_score":
        return Decimal(raw)
    if column in {"production_rank", "annotator_a_label", "annotator_b_label", "relevance"}:
        return int(raw)
    if column == "is_simulated":
        return raw == "true"
    if column in {"adjudicator_id", "adjudication_note"} and raw == "":
        return None
    return raw


def load_csv(path: Path) -> dict:
    data = path.read_bytes()
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != CSV_COLUMNS:
            fail(f"CSV header mismatch: {reader.fieldnames}")
        rows = []
        for raw in reader:
            rows.append({column: parse_csv_value(column, raw[column]) for column in CSV_COLUMNS})
    return {
        "rows": rows,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "path": path.relative_to(REPO_ROOT).as_posix(),
    }


def load_database(conn) -> list[dict]:
    result = conn.execute(
        text(
            "SELECT id, org_id, site_id, created_at, created_by, updated_at, deleted_at, "
            + ", ".join(CSV_COLUMNS)
            + " FROM calib.match_eval WHERE deleted_at IS NULL "
            "ORDER BY demand_pid, production_rank"
        )
    )
    return [dict(row) for row in result.mappings()]


def check_schema(conn) -> dict:
    version = conn.execute(text("SHOW server_version")).scalar_one()
    if not str(version).startswith("16."):
        fail(f"PostgreSQL 16 required, server reports {version}")
    revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    if revision != "0001_match_eval":
        fail(f"unexpected alembic revision {revision}")
    regclass = conn.execute(text("SELECT to_regclass('calib.match_eval')")).scalar_one()
    if regclass is None:
        fail("calib.match_eval does not exist")

    columns = {
        row[0]: row[1]
        for row in conn.execute(
            text(
                "SELECT column_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'calib' AND table_name = 'match_eval'"
            )
        ).all()
    }
    missing = sorted(set(STANDARD_COLUMNS + CSV_COLUMNS) - set(columns))
    if missing:
        fail(f"missing columns: {missing}")
    feature_columns = sorted(set(FEATURE_COLUMNS) & set(columns))
    if feature_columns != sorted(FEATURE_COLUMNS):
        fail(f"feature column set mismatch: {feature_columns}")
    nullable_allowed = {"deleted_at", "adjudicator_id", "adjudication_note"}
    for column in STANDARD_COLUMNS + CSV_COLUMNS:
        if column in nullable_allowed:
            if columns[column] != "YES":
                fail(f"{column} must be nullable")
        elif columns[column] != "NO":
            fail(f"{column} must be NOT NULL")

    constraints = {
        row[0]
        for row in conn.execute(
            text(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = 'calib.match_eval'::regclass"
            )
        ).all()
    }
    missing_constraints = sorted(EXPECTED_CONSTRAINTS - constraints)
    if missing_constraints:
        fail(f"missing constraints: {missing_constraints}")
    return {
        "server_version": str(version),
        "alembic_revision": revision,
        "columns": len(columns),
        "constraints": len(constraints),
    }


def check_rows(rows: list[dict]) -> dict:
    if len(rows) != EXPECTED_ROWS:
        fail(f"expected {EXPECTED_ROWS} rows, found {len(rows)}")
    demands = defaultdict(list)
    for row in rows:
        demands[row["demand_pid"]].append(row)
    if len(demands) != EXPECTED_DEMANDS:
        fail(f"expected {EXPECTED_DEMANDS} demand cards, found {len(demands)}")
    for demand, items in demands.items():
        if len(items) != PAIRS_PER_DEMAND:
            fail(f"{demand}: expected {PAIRS_PER_DEMAND} candidates, found {len(items)}")
        ranks = sorted(item["production_rank"] for item in items)
        if ranks != list(range(1, PAIRS_PER_DEMAND + 1)):
            fail(f"{demand}: production_rank is not a permutation of 1..{PAIRS_PER_DEMAND}")
    pairs = {(row["demand_pid"], row["candidate_pid"]) for row in rows}
    if len(pairs) != EXPECTED_ROWS:
        fail("duplicate demand/candidate pairs")
    for row in rows:
        if not row["demand_pid"].startswith("D") or not row["candidate_pid"].startswith("C"):
            fail(f"unexpected pid format: {row['demand_pid']}/{row['candidate_pid']}")
        if row["dataset_version"] != DATASET_VERSION:
            fail(f"unexpected dataset_version {row['dataset_version']}")
        if row["is_simulated"] is not True:
            fail("is_simulated must be true for every row")
        for column in FEATURE_COLUMNS:
            value = row[column]
            if not isinstance(value, Decimal):
                fail(f"{column} is not numeric: {value!r}")
            if value < 0 or value > 100:
                fail(f"{column} outside 0..100: {value}")
            if value != value.quantize(Decimal("0.01")):
                fail(f"{column} has more than 2 decimals: {value}")
        if row["production_score"] < 0 or row["production_score"] > 100:
            fail(f"production_score outside 0..100: {row['production_score']}")
        if row["production_score"] != row["production_score"].quantize(Decimal("0.0001")):
            fail(f"production_score has more than 4 decimals: {row['production_score']}")
        for column in ("annotator_a_label", "annotator_b_label", "relevance"):
            if row[column] not in (0, 1, 2, 3):
                fail(f"{column} outside 0..3: {row[column]}")
    return {
        "rows": len(rows),
        "demands": len(demands),
        "pairs_per_demand": sorted({len(items) for items in demands.values()}),
    }


def check_production_score(rows: list[dict]) -> dict:
    mismatches = []
    for row in rows:
        features = {column: row[column] for column in FEATURE_COLUMNS}
        expected = calibration_score(features)
        if expected != row["production_score"]:
            mismatches.append(
                f"{row['demand_pid']}/{row['candidate_pid']}: stored {row['production_score']} != recomputed {expected}"
            )
    if mismatches:
        fail("score mismatches: " + "; ".join(mismatches[:5]))
    return {"checked": len(rows), "first_example": f"{rows[0]['demand_pid']}/{rows[0]['candidate_pid']}={rows[0]['production_score']}"}


def check_production_rank(rows: list[dict]) -> dict:
    demands = defaultdict(list)
    for row in rows:
        demands[row["demand_pid"]].append(row)
    mismatches = []
    for demand, items in demands.items():
        expected = {
            item["candidate_pid"]: rank
            for rank, item in enumerate(
                sorted(
                    items,
                    key=lambda item: (-calibration_score({c: item[c] for c in FEATURE_COLUMNS}), item["candidate_pid"]),
                ),
                start=1,
            )
        }
        for item in items:
            if item["production_rank"] != expected[item["candidate_pid"]]:
                mismatches.append(
                    f"{demand}/{item['candidate_pid']}: stored {item['production_rank']} != recomputed {expected[item['candidate_pid']]}"
                )
    if mismatches:
        fail("rank mismatches: " + "; ".join(mismatches[:5]))
    return {"demands": len(demands), "ranks_checked": len(rows)}


def check_label_contract(rows: list[dict]) -> dict:
    disagreements = 0
    adjudicated = 0
    consensus = 0
    for row in rows:
        a = row["annotator_a_label"]
        b = row["annotator_b_label"]
        final = row["relevance"]
        source = row["label_source"]
        if source == "consensus":
            consensus += 1
            if a != b:
                fail(f"{row['demand_pid']}/{row['candidate_pid']}: consensus row has different labels")
            if final != a:
                fail(f"{row['demand_pid']}/{row['candidate_pid']}: consensus relevance {final} != {a}")
            if row["adjudicator_id"] is not None or row["adjudication_note"] is not None:
                fail(f"{row['demand_pid']}/{row['candidate_pid']}: consensus row has adjudication fields")
        elif source == "adjudicated":
            adjudicated += 1
            if a == b:
                fail(
                    f"{row['demand_pid']}/{row['candidate_pid']}: adjudication is only "
                    "for independent disagreements"
                )
            disagreements += 1
            if not row["adjudicator_id"]:
                fail(f"{row['demand_pid']}/{row['candidate_pid']}: missing adjudicator_id")
            note = row["adjudication_note"] or ""
            if not note.strip():
                fail(f"{row['demand_pid']}/{row['candidate_pid']}: empty adjudication note")
            for needle in (f"A={a}", f"B={b}"):
                if needle not in note:
                    fail(f"{row['demand_pid']}/{row['candidate_pid']}: note missing {needle!r}")
        else:
            fail(f"{row['demand_pid']}/{row['candidate_pid']}: unknown label_source {source}")
    if consensus + adjudicated != len(rows):
        fail(f"consensus {consensus} + adjudicated {adjudicated} != rows {len(rows)}")
    if consensus == 0 or adjudicated == 0:
        fail("need at least one consensus and one adjudicated row")
    relevance_counts = Counter(row["relevance"] for row in rows)
    if set(relevance_counts) != {0, 1, 2, 3}:
        fail(f"all four relevance levels must occur: {dict(relevance_counts)}")
    return {
        "consensus": consensus,
        "disagreements": disagreements,
        "adjudicated": adjudicated,
    }


def check_kappa(rows: list[dict]) -> dict:
    metrics = cohen_kappa(
        [row["annotator_a_label"] for row in rows],
        [row["annotator_b_label"] for row in rows],
        categories=4,
    )
    if metrics["kappa"] < float(KAPPA_MIN):
        fail(f"kappa {metrics['kappa']} below threshold {KAPPA_MIN}")
    metrics["threshold"] = float(KAPPA_MIN)
    return metrics


def check_csv_match(rows: list[dict], csv_payload: dict) -> dict:
    csv_rows = csv_payload["rows"]
    db_by_key = {(row["demand_pid"], row["candidate_pid"]): row for row in rows}
    csv_by_key = {(row["demand_pid"], row["candidate_pid"]): row for row in csv_rows}
    if set(db_by_key) != set(csv_by_key):
        only_db = sorted(set(db_by_key) - set(csv_by_key))[:5]
        only_csv = sorted(set(csv_by_key) - set(db_by_key))[:5]
        fail(f"pair sets differ; only in db {only_db}, only in csv {only_csv}")
    mismatches = []
    for key, csv_row in csv_by_key.items():
        db_row = db_by_key[key]
        for column in CSV_COLUMNS:
            if db_row[column] != csv_row[column]:
                mismatches.append(f"{key[0]}/{key[1]}.{column}: db={db_row[column]!r} csv={csv_row[column]!r}")
    if mismatches:
        fail("CSV/database mismatches: " + "; ".join(mismatches[:5]))
    return {
        "rows": len(csv_rows),
        "columns": len(CSV_COLUMNS),
        "csv_sha256": csv_payload["sha256"],
        "csv_bytes": csv_payload["bytes"],
    }


def check_feedback_alignment(rows: list[dict]) -> dict:
    with EVENTS_PATH.open("r", encoding="utf-8", newline="") as handle:
        events = list(csv.DictReader(handle))
    row_pairs = [(row["demand_pid"], row["candidate_pid"]) for row in rows]
    event_pairs = [(event["demand_pid"], event["candidate_pid"]) for event in events]
    if len(events) != len(rows) or set(event_pairs) != set(row_pairs):
        fail(
            f"feedback sidecar pairs {len(event_pairs)} do not equal database rows {len(row_pairs)}"
        )
    by_pair = {(event["demand_pid"], event["candidate_pid"]): event for event in events}
    reference = {
        "rejected_or_not_interested": 0,
        "member_interested": 1,
        "manager_adopted": 2,
        "matchmaking_or_deal": 3,
    }
    matches = 0
    for row in rows:
        pair = (row["demand_pid"], row["candidate_pid"])
        event = by_pair.get(pair)
        if event is None:
            fail(f"{pair[0]}/{pair[1]}: missing feedback event")
        name = event["feedback_event"]
        if name == NO_FEEDBACK:
            fail(f"{pair[0]}/{pair[1]}: no-feedback pair leaked into the evaluation set")
        if name not in reference:
            fail(f"{pair[0]}/{pair[1]}: unknown feedback event {name!r}")
        if not str(event.get("feedback_evidence", "")).strip():
            fail(f"{pair[0]}/{pair[1]}: feedback event has no evidence narrative")
        if int(row["relevance"]) == reference[name]:
            matches += 1
    return {
        "events": len(events),
        "reference_matches": matches,
        "reference_agreement_rate": round(matches / len(rows), 6),
    }


def check_generator_reproduction() -> dict:
    payload, events_payload, feedback_summary, _, _excluded_payload = build_payload()
    expected_summary = (
        json.dumps(feedback_summary, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    for path, expected in (
        (DEFAULT_CSV, payload),
        (EVENTS_PATH, events_payload),
        (FEEDBACK_SUMMARY_PATH, expected_summary),
    ):
        current = path.read_bytes()
        if current != expected:
            fail(
                f"{path.name} differs from regenerated bytes "
                f"(checked-in sha256 {hashlib.sha256(current).hexdigest()}, "
                f"regenerated {hashlib.sha256(expected).hexdigest()})"
            )
    return {"files": 3, "bytes": len(payload) + len(events_payload) + len(expected_summary)}


def check_pii() -> dict:
    result = scan_paths(DEFAULT_PATHS)
    if result["status"] != "PASS":
        fail(f"PII scan failed: missing={result['missing']} findings={result['findings'][:3]}")
    return {
        "files": len(result["files"]),
        "findings": result["findings_count"],
        "excluded": result.get("excluded", []),
        "sha256": {item["path"]: item["sha256"] for item in result["files"]},
    }


def check_annotation_spec() -> dict:
    result = check_spec(SPEC)
    if result["status"] != "PASS":
        fail(f"spec check failed: {result['errors']}")
    return {
        "positive": result["positive"],
        "negative": result["negative"],
        "per_level": result["per_level"],
        "sha256": result["sha256"],
    }


def validate_connection(conn, csv_path: Path = DEFAULT_CSV) -> dict:
    checks: dict[str, dict] = {}

    def record(name: str, fn) -> None:
        try:
            detail = fn()
            checks[name] = {"ok": True, "detail": detail}
        except Exception as exc:  # a failed check must be reported, not crash the run
            checks[name] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}

    rows: list[dict] = []
    record("schema", lambda: check_schema(conn))
    try:
        rows = load_database(conn)
        checks["load_rows"] = {"ok": True, "detail": {"rows": len(rows)}}
    except Exception as exc:
        checks["load_rows"] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
        for name in ("row_counts", "production_score", "production_rank", "label_contract", "cohen_kappa", "csv_match"):
            checks[name] = {"ok": False, "detail": "database rows could not be loaded"}

    if rows:
        record("row_counts", lambda: check_rows(rows))
        record("production_score", lambda: check_production_score(rows))
        record("production_rank", lambda: check_production_rank(rows))
        record("label_contract", lambda: check_label_contract(rows))
        record("feedback_alignment", lambda: check_feedback_alignment(rows))
        record("cohen_kappa", lambda: check_kappa(rows))
        try:
            csv_payload = load_csv(csv_path)
            checks["csv_load"] = {
                "ok": True,
                "detail": {"path": csv_payload["path"], "sha256": csv_payload["sha256"], "bytes": csv_payload["bytes"]},
            }
            record("csv_match", lambda: check_csv_match(rows, csv_payload))
        except Exception as exc:
            checks["csv_load"] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
            checks["csv_match"] = {"ok": False, "detail": "CSV could not be loaded"}

    record("generator_reproduction", check_generator_reproduction)
    record("pii_scan", check_pii)
    record("annotation_spec", check_annotation_spec)

    metrics = {}
    if rows:
        kappa = cohen_kappa(
            [row["annotator_a_label"] for row in rows],
            [row["annotator_b_label"] for row in rows],
            categories=4,
        )
        metrics = {
            "rows": len(rows),
            "demands": len({row["demand_pid"] for row in rows}),
            "pairs_per_demand": dict(Counter(Counter(row["demand_pid"] for row in rows).values())),
            "consensus": sum(1 for row in rows if row["label_source"] == "consensus"),
            "adjudicated": sum(1 for row in rows if row["label_source"] == "adjudicated"),
            "consensus_overridden": sum(
                1
                for row in rows
                if row["label_source"] == "adjudicated"
                and row["annotator_a_label"] == row["annotator_b_label"]
            ),
            "relevance_counts": dict(Counter(str(row["relevance"]) for row in rows)),
            "kappa": kappa["kappa"],
            "observed_agreement": kappa["observed_agreement"],
            "expected_agreement": kappa["expected_agreement"],
            "disagreements": kappa["disagreements"],
        }
    passed = bool(checks) and all(item["ok"] for item in checks.values())
    return {
        "status": "PASS" if passed else "FAIL",
        "checks": checks,
        "metrics": metrics,
        "failed_checks": [name for name, item in checks.items() if not item["ok"]],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"), help="PostgreSQL 16 URL")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--json", type=Path, help="write the report to this path")
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("--database-url or DATABASE_URL is required")
    engine = create_engine(args.database_url)
    with engine.connect() as conn:
        result = validate_connection(conn, args.csv)
    engine.dispose()
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    print(text)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())