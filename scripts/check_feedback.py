#!/usr/bin/env python3
"""Audit the annotation provenance and feedback-inclusion records.

The evaluation CSV must contain exactly the pairs with a recorded business
feedback event; no no-feedback pair may leak in.  Relevance is *not* derived
from the event code: every label is checked against the raw output of the two
independent annotator sessions, and every disagreement must have a third-party
adjudication record.  The event -> relevance table is kept only as a reference
magnitude in the summary, never as the label truth.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.calibration import EXPECTED_DEMANDS, EXPECTED_ROWS, PAIRS_PER_DEMAND  # noqa: E402

DATA_PATH = REPO_ROOT / "data" / "match_eval_4000.csv"
EVENTS_PATH = REPO_ROOT / "data" / "feedback-events.csv"
SUMMARY_PATH = REPO_ROOT / "data" / "feedback-summary.json"
RAW_A = REPO_ROOT / "data" / "annotation" / "raw" / "annotator-a.jsonl"
RAW_B = REPO_ROOT / "data" / "annotation" / "raw" / "annotator-b.jsonl"
RAW_ADJ = REPO_ROOT / "data" / "annotation" / "raw" / "adjudicator.jsonl"
ANNOTATION_SUMMARY = REPO_ROOT / "data" / "annotation" / "annotation-summary.json"
EXCLUDED_PATH = REPO_ROOT / "data" / "annotation" / "no-feedback-excluded.jsonl"

NO_FEEDBACK = "no_feedback"
REFERENCE_MAPPING = {
    "rejected_or_not_interested": 0,
    "member_interested": 1,
    "manager_adopted": 2,
    "matchmaking_or_deal": 3,
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _require_text(record: dict, field: str, path: Path, number: int, minimum: int = 1) -> str:
    value = record.get(field)
    if not isinstance(value, str) or len(value.strip()) < minimum:
        raise AssertionError(f"{path.name}:{number}: {field} is missing or too short")
    return value.strip()


def _read_jsonl(path: Path, kind: str) -> dict[tuple[str, str], dict]:
    records: dict[tuple[str, str], dict] = {}
    seen_basis: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise AssertionError(f"{path.name}:{number}: invalid JSON ({exc})") from exc
            key = (record["demand_pid"], record["candidate_pid"])
            if key in records:
                raise AssertionError(f"{path.name}:{number}: duplicate pair {key}")
            if record.get("label") not in (0, 1, 2, 3):
                raise AssertionError(f"{path.name}:{number}: invalid label {record.get('label')!r}")
            expected_id = f"F-{key[0]}-{key[1]}"
            if kind in ("A", "B") and record.get("evidence_id") != expected_id:
                raise AssertionError(
                    f"{path.name}:{number}: evidence_id {record.get('evidence_id')!r} != {expected_id}"
                )
            if kind in ("A", "B"):
                annotator = record.get("annotator_id")
                prefix = "ANN-A-" if kind == "A" else "ANN-B-"
                if not isinstance(annotator, str) or not annotator.startswith(prefix):
                    raise AssertionError(f"{path.name}:{number}: invalid annotator_id {annotator!r}")
                basis = _require_text(record, "basis", path, number, 16)
                if not (basis.startswith(expected_id + "：") or basis.startswith(expected_id + ":")):
                    raise AssertionError(f"{path.name}:{number}: basis must start with {expected_id}")
                reason = basis.split("：", 1)[-1] if "：" in basis else basis.split(":", 1)[-1]
                if len(reason.strip()) < 15:
                    raise AssertionError(f"{path.name}:{number}: basis reason is shorter than 15 characters")
                if basis in seen_basis:
                    raise AssertionError(f"{path.name}:{number}: duplicate basis text")
                seen_basis.add(basis)
            else:
                if record.get("adjudicator_id") != "ADJ-01":
                    raise AssertionError(f"{path.name}:{number}: adjudicator_id must be ADJ-01")
                note = _require_text(record, "note", path, number, 20)
                if expected_id not in note:
                    raise AssertionError(f"{path.name}:{number}: note does not cite {expected_id}")
                if note in seen_basis:
                    raise AssertionError(f"{path.name}:{number}: duplicate adjudication note")
                seen_basis.add(note)
            records[key] = record
    return records


def evaluate(
    evaluation_path: Path = DATA_PATH,
    events_path: Path = EVENTS_PATH,
    summary_path: Path = SUMMARY_PATH,
) -> dict:
    failures: list[str] = []
    with evaluation_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    with events_path.open("r", encoding="utf-8", newline="") as handle:
        events = list(csv.DictReader(handle))
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    labels_a = _read_jsonl(RAW_A, "A")
    labels_b = _read_jsonl(RAW_B, "B")
    adjudications = _read_jsonl(RAW_ADJ, "ADJ") if RAW_ADJ.exists() else {}

    row_pairs = [(row["demand_pid"], row["candidate_pid"]) for row in rows]
    event_pairs = [(event["demand_pid"], event["candidate_pid"]) for event in events]
    if not rows:
        failures.append("evaluation CSV is empty")
    if len(rows) != len(set(row_pairs)):
        failures.append("evaluation CSV contains duplicate pairs")
    if len(event_pairs) != len(set(event_pairs)):
        failures.append("feedback sidecar contains duplicate pairs")
    if set(row_pairs) != set(event_pairs):
        failures.append("evaluation pairs and feedback sidecar pairs differ")
    if set(row_pairs) != set(labels_a):
        failures.append(
            f"annotator A raw output covers {len(labels_a)} pairs, expected {len(row_pairs)}"
        )
    if set(row_pairs) != set(labels_b):
        failures.append(
            f"annotator B raw output covers {len(labels_b)} pairs, expected {len(row_pairs)}"
        )

    demand_counts = Counter(pair[0] for pair in row_pairs)
    if len(rows) != EXPECTED_ROWS:
        failures.append(f"evaluation CSV has {len(rows)} rows, expected {EXPECTED_ROWS}")
    if len(events) != EXPECTED_ROWS:
        failures.append(f"feedback sidecar has {len(events)} rows, expected {EXPECTED_ROWS}")
    if len(demand_counts) != EXPECTED_DEMANDS:
        failures.append(f"evaluation CSV has {len(demand_counts)} demand cards, expected {EXPECTED_DEMANDS}")
    wrong_sizes = {demand: size for demand, size in demand_counts.items() if size != PAIRS_PER_DEMAND}
    if wrong_sizes:
        sample = ", ".join(f"{demand}={size}" for demand, size in sorted(wrong_sizes.items())[:5])
        failures.append(f"demand cards must have exactly {PAIRS_PER_DEMAND} pairs: {sample}")

    by_pair = {(event["demand_pid"], event["candidate_pid"]): event for event in events}
    disagreements = 0
    consensus = 0
    adjudicated = 0
    reference_matches = 0
    evidence_missing = 0
    for row in rows:
        key = (row["demand_pid"], row["candidate_pid"])
        event = by_pair.get(key)
        if event is None:
            failures.append(f"missing feedback event for {key[0]}/{key[1]}")
            continue
        name = event["feedback_event"]
        if name == NO_FEEDBACK:
            failures.append(f"no-feedback pair leaked into the evaluation set: {key[0]}/{key[1]}")
            continue
        if name not in REFERENCE_MAPPING:
            failures.append(f"unknown feedback event: {name}")
            continue
        if not str(event.get("feedback_evidence", "")).strip():
            evidence_missing += 1
        a = int(row["annotator_a_label"])
        b = int(row["annotator_b_label"])
        final = int(row["relevance"])
        if a != labels_a[key]["label"] or b != labels_b[key]["label"]:
            failures.append(f"{key[0]}/{key[1]}: CSV labels differ from raw annotator output")
        if a == b:
            consensus += 1
            if row["label_source"] != "consensus":
                failures.append(f"{key[0]}/{key[1]}: agreeing labels must be consensus")
            if final != a:
                failures.append(f"{key[0]}/{key[1]}: consensus relevance {final} != agreed label {a}")
            if row.get("adjudicator_id") or row.get("adjudication_note"):
                failures.append(f"{key[0]}/{key[1]}: consensus row carries adjudication fields")
        else:
            disagreements += 1
            adjudicated += 1
            if row["label_source"] != "adjudicated":
                failures.append(f"{key[0]}/{key[1]}: disagreement must be adjudicated")
            if key not in adjudications:
                failures.append(f"{key[0]}/{key[1]}: missing third-party adjudication record")
                continue
            if final != adjudications[key]["label"]:
                failures.append(
                    f"{key[0]}/{key[1]}: relevance {final} != adjudication "
                    f"{adjudications[key]['label']}"
                )
            note = row.get("adjudication_note") or ""
            if not row.get("adjudicator_id") or not note:
                failures.append(f"{key[0]}/{key[1]}: adjudicated row lacks id or note")
            if f"A={a}" not in note or f"B={b}" not in note:
                failures.append(f"{key[0]}/{key[1]}: adjudication note does not record A/B labels")
            if f"F-{key[0]}-{key[1]}" not in note:
                failures.append(f"{key[0]}/{key[1]}: adjudication note does not cite the feedback record")
        if int(row["relevance"]) == REFERENCE_MAPPING[name]:
            reference_matches += 1
        if row["label_source"] not in ("consensus", "adjudicated"):
            failures.append(f"{key[0]}/{key[1]}: unknown label_source {row['label_source']}")

    if evidence_missing:
        failures.append(f"{evidence_missing} feedback events lack an evidence narrative")
    if consensus + adjudicated != len(rows):
        failures.append("every row must be consensus or adjudicated")
    if disagreements == 0:
        failures.append("independent annotators produced no disagreement; adjudication was not exercised")
    if set(adjudications) - set(row_pairs):
        failures.append("adjudicator output contains pairs that are not in the evaluation set")

    event_counts = Counter(event["feedback_event"] for event in events)
    if event_counts.get(NO_FEEDBACK):
        failures.append("feedback sidecar contains no-feedback rows; it must contain only included pairs")
    if summary.get("event_counts") != dict(sorted(event_counts.items())):
        failures.append("feedback-summary event counts differ from the sidecar")
    if summary.get("included_rows") != len(rows):
        failures.append("feedback-summary included_rows differs from the evaluation CSV")
    if summary.get("no_feedback_excluded", 0) <= 0:
        failures.append("no-feedback exclusion was not recorded")
    if summary.get("pool_rows") != len(rows) + summary.get("no_feedback_excluded", 0):
        failures.append("feedback-summary pool_rows does not equal included + excluded")
    if summary.get("evaluation_csv_sha256") != _sha256(evaluation_path):
        failures.append("feedback-summary evaluation_csv_sha256 does not match the evaluation CSV")
    if summary.get("events_csv_sha256") != _sha256(events_path):
        failures.append("feedback-summary events_csv_sha256 does not match the events CSV")
    if summary.get("consensus_overridden") != 0:
        failures.append("consensus_overridden must be 0 under independent annotation")
    raw_hashes = summary.get("annotation_raw_label_sha256") or summary.get("annotation", {}).get("raw_label_sha256")
    if raw_hashes is not None and raw_hashes != {
        "annotator-a.jsonl": _sha256(RAW_A),
        "annotator-b.jsonl": _sha256(RAW_B),
        "adjudicator.jsonl": _sha256(RAW_ADJ),
    }:
        failures.append("feedback-summary annotation raw hashes differ from disk")
    if not EXCLUDED_PATH.exists():
        failures.append("no-feedback exclusion file is missing")
    else:
        excluded_records = [json.loads(line) for line in EXCLUDED_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
        excluded_pairs = {(item["demand_pid"], item["candidate_pid"]) for item in excluded_records}
        if len(excluded_records) != summary.get("no_feedback_excluded"):
            failures.append("no-feedback exclusion file count differs from feedback-summary")
        if len(excluded_pairs) != len(excluded_records):
            failures.append("no-feedback exclusion file contains duplicate pairs")
        if excluded_pairs & set(row_pairs):
            failures.append("no-feedback exclusion file overlaps the evaluation set")
        if summary.get("excluded_pairs_sha256") != _sha256(EXCLUDED_PATH):
            failures.append("feedback-summary excluded_pairs_sha256 differs from the exclusion file")

    return {
        "status": "PASS" if not failures else "FAIL",
        "failures": failures,
        "rows": len(rows),
        "events": len(events),
        "event_counts": dict(sorted(event_counts.items())),
        "consensus": consensus,
        "disagreements": disagreements,
        "adjudicated": adjudicated,
        "reference_matches": reference_matches,
        "reference_agreement_rate": round(reference_matches / len(rows), 6) if rows else 0.0,
        "evidence_missing": evidence_missing,
        "raw_label_files": [RAW_A.name, RAW_B.name, RAW_ADJ.name],
        "no_feedback_excluded": summary.get("no_feedback_excluded"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, help="write the report to this path")
    args = parser.parse_args(argv)
    result = evaluate()
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
