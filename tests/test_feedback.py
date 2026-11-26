"""Regression checks for the independent-annotation provenance pipeline."""
from __future__ import annotations

import csv
import shutil
from pathlib import Path

from scripts.check_feedback import evaluate


def test_feedback_truth_check_passes():
    result = evaluate()
    assert result["status"] == "PASS", result["failures"]
    assert result["rows"] == 4000
    assert result["no_feedback_excluded"] > 0


def test_tampered_feedback_event_fails(tmp_path: Path):
    events_path = tmp_path / "feedback-events.csv"
    shutil.copyfile(Path("data/feedback-events.csv"), events_path)
    with events_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    rows[0]["feedback_event"] = "matchmaking_or_deal" if rows[0]["feedback_event"] != "matchmaking_or_deal" else "rejected_or_not_interested"
    with events_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["demand_pid", "candidate_pid", "feedback_event", "feedback_evidence"])
        writer.writeheader()
        writer.writerows(rows)
    result = evaluate(events_path=events_path)
    assert result["status"] == "FAIL"
    assert any("does not match event" in failure or "sha256" in failure for failure in result["failures"])

def test_missing_pair_fails_even_when_summary_is_synced(tmp_path: Path):
    csv_path = tmp_path / "match_eval_4000.csv"
    events_path = tmp_path / "feedback-events.csv"
    summary_path = tmp_path / "feedback-summary.json"
    shutil.copyfile(Path("data/match_eval_4000.csv"), csv_path)
    shutil.copyfile(Path("data/feedback-events.csv"), events_path)

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    with events_path.open("r", encoding="utf-8", newline="") as handle:
        event_rows = list(csv.DictReader(handle))
    dropped = (csv_rows[-1]["demand_pid"], csv_rows[-1]["candidate_pid"])
    csv_rows = [row for row in csv_rows if (row["demand_pid"], row["candidate_pid"]) != dropped]
    event_rows = [row for row in event_rows if (row["demand_pid"], row["candidate_pid"]) != dropped]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(csv_rows[0]))
        writer.writeheader()
        writer.writerows(csv_rows)
    with events_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(event_rows[0]))
        writer.writeheader()
        writer.writerows(event_rows)

    import hashlib
    import json
    from collections import Counter

    summary = json.loads(Path("data/feedback-summary.json").read_text(encoding="utf-8"))
    summary["evaluation_csv_sha256"] = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    summary["events_csv_sha256"] = hashlib.sha256(events_path.read_bytes()).hexdigest()
    summary["included_rows"] = len(csv_rows)
    summary["pool_rows"] = summary["no_feedback_excluded"] + len(csv_rows)
    summary["event_counts"] = dict(sorted(Counter(row["feedback_event"] for row in event_rows).items()))
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    result = evaluate(evaluation_path=csv_path, events_path=events_path, summary_path=summary_path)
    assert result["status"] == "FAIL"
    assert any("3999 rows" in failure for failure in result["failures"]), result["failures"]

