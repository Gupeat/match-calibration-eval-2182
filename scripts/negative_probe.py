#!/usr/bin/env python3
"""Negative probes: mutate one thing in a savepoint and prove validation fails.

Each database case is rolled back, so the target database is unchanged.  A case
passes only when the named validator check reports a failure; a validator that
still says PASS would make the probe fail.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.scan_pii import scan_text  # noqa: E402
from scripts.validate_eval import validate_connection  # noqa: E402


def _first_row(conn, where: str = "TRUE") -> tuple[str, str]:
    row = conn.execute(
        text(
            "SELECT demand_pid, candidate_pid FROM calib.match_eval "
            f"WHERE deleted_at IS NULL AND {where} "
            "ORDER BY demand_pid, production_rank LIMIT 1"
        )
    ).one()
    return row[0], row[1]


def _case(conn, name: str, expected_check: str, mutate) -> dict:
    savepoint = conn.begin_nested()
    try:
        mutate(conn)
        result = validate_connection(conn)
        target_ok = result["checks"].get(expected_check, {}).get("ok")
        return {
            "case": name,
            "expected_check": expected_check,
            "validator_status": result["status"],
            "target_check_ok": target_ok,
            "failed_checks": result["failed_checks"],
            "passed": result["status"] == "FAIL" and target_ok is False,
        }
    finally:
        savepoint.rollback()


def run_negative_probes(conn) -> dict:
    cases: list[dict] = []

    def score_tamper(c):
        demand, candidate = _first_row(c)
        c.execute(
            text(
                "UPDATE calib.match_eval SET production_score = production_score + 0.0001 "
                "WHERE demand_pid = :demand AND candidate_pid = :candidate"
            ),
            {"demand": demand, "candidate": candidate},
        )

    cases.append(_case(conn, "score_tamper", "production_score", score_tamper))

    def rank_tamper(c):
        demand = c.execute(
            text("SELECT demand_pid FROM calib.match_eval ORDER BY demand_pid LIMIT 1")
        ).scalar_one()
        rows = c.execute(
            text(
                "SELECT candidate_pid, production_rank FROM calib.match_eval "
                "WHERE demand_pid = :demand AND production_rank IN (1, 2)"
            ),
            {"demand": demand},
        ).all()
        by_rank = {rank: candidate for candidate, rank in rows}
        c.execute(text("ALTER TABLE calib.match_eval DROP CONSTRAINT uq_match_eval_demand_rank"))
        c.execute(
            text(
                "UPDATE calib.match_eval SET production_rank = CASE candidate_pid "
                "WHEN :first THEN 2 WHEN :second THEN 1 END "
                "WHERE demand_pid = :demand AND candidate_pid IN (:first, :second)"
            ),
            {"first": by_rank[1], "second": by_rank[2], "demand": demand},
        )

    cases.append(_case(conn, "rank_tamper", "production_rank", rank_tamper))

    def unadjudicated(c):
        demand, candidate = _first_row(c, "annotator_a_label = annotator_b_label")
        c.execute(text("ALTER TABLE calib.match_eval DROP CONSTRAINT ck_match_eval_adjudication"))
        c.execute(
            text(
                "UPDATE calib.match_eval SET annotator_b_label = (annotator_a_label + 1) % 4 "
                "WHERE demand_pid = :demand AND candidate_pid = :candidate"
            ),
            {"demand": demand, "candidate": candidate},
        )

    cases.append(_case(conn, "unadjudicated_disagreement", "label_contract", unadjudicated))

    def missing_row(c):
        demand, candidate = _first_row(c)
        c.execute(
            text("DELETE FROM calib.match_eval WHERE demand_pid = :demand AND candidate_pid = :candidate"),
            {"demand": demand, "candidate": candidate},
        )

    cases.append(_case(conn, "missing_row", "row_counts", missing_row))

    def feature_out_of_range(c):
        demand, candidate = _first_row(c)
        c.execute(text("ALTER TABLE calib.match_eval DROP CONSTRAINT ck_match_eval_features_range"))
        c.execute(
            text(
                "UPDATE calib.match_eval SET label_match_score = 101 "
                "WHERE demand_pid = :demand AND candidate_pid = :candidate"
            ),
            {"demand": demand, "candidate": candidate},
        )

    cases.append(_case(conn, "feature_out_of_range", "row_counts", feature_out_of_range))

    def kappa_drop(c):
        c.execute(text("ALTER TABLE calib.match_eval DROP CONSTRAINT ck_match_eval_adjudication"))
        c.execute(
            text(
                "UPDATE calib.match_eval SET annotator_a_label = 0, annotator_b_label = 1, "
                "relevance = 0, label_source = 'adjudicated', adjudicator_id = 'ADJ-01', "
                "adjudication_note = 'A=0、B=1；复核证据=复核驳回或会员不感兴趣；证据优先规则=模拟反例'"
            )
        )

    cases.append(_case(conn, "kappa_below_threshold", "cohen_kappa", kappa_drop))

    detector_text = (
        "联系 138" + "0013" + "8000 或 test" + "@" + "example.com，"
        "访问 ht" + "tps://example" + ".invalid"
    )
    detector_findings = scan_text(detector_text, "<negative-probe>")
    detector_kinds = sorted({finding["kind"] for finding in detector_findings})
    return {
        "status": "PASS" if all(case["passed"] for case in cases) else "FAIL",
        "cases": cases,
        "pii_detector": {
            "injected": ["mobile_cn", "email", "url"],
            "detected": detector_kinds,
            "passed": {"mobile_cn", "email", "url"}.issubset(set(detector_kinds)),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"), help="PostgreSQL 16 URL")
    parser.add_argument("--json", type=Path, help="write the report to this path")
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("--database-url or DATABASE_URL is required")
    engine = create_engine(args.database_url)
    try:
        with engine.connect() as conn:
            transaction = conn.begin()
            try:
                result = run_negative_probes(conn)
            finally:
                transaction.rollback()
    finally:
        engine.dispose()
    result["pii_detector"]["passed"] = bool(result["pii_detector"]["passed"])
    result["status"] = "PASS" if (
        all(case["passed"] for case in result["cases"]) and result["pii_detector"]["passed"]
    ) else "FAIL"
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
