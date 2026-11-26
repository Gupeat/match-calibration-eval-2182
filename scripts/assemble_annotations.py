#!/usr/bin/env python3
"""Merge the eight per-batch annotation files and record provenance.

Each batch was produced by a separate independent subagent session.  This
script validates the batch outputs before merging, then writes sessions.json
with the material hashes, output hashes and file completion timestamps.  It
does not invent session start times: the runner did not expose them, so the
recorded timestamp is explicitly the output file's mtime.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ANNOTATION = REPO_ROOT / "data" / "annotation"
RAW = ANNOTATION / "raw"
PARTIAL = RAW / "partial"
MATERIALS = ANNOTATION / "materials"
SESSIONS = ANNOTATION / "sessions.json"

BATCHES = [f"{index:02d}" for index in range(1, 9)]
PER_BATCH = 500
TOTAL = 4000


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise SystemExit(f"FAIL {path.name}:{number}: invalid JSON ({exc})") from exc
    return rows


def validate(rows: list[dict], side: str, batch: str) -> None:
    if len(rows) != PER_BATCH:
        raise SystemExit(f"FAIL {side}-batch-{batch}: {len(rows)} rows, expected {PER_BATCH}")
    seen_pairs: set[tuple[str, str]] = set()
    seen_basis: set[str] = set()
    for row in rows:
        key = (row["demand_pid"], row["candidate_pid"])
        if key in seen_pairs:
            raise SystemExit(f"FAIL {side}-batch-{batch}: duplicate pair {key}")
        seen_pairs.add(key)
        expected_id = f"F-{key[0]}-{key[1]}"
        if row.get("evidence_id") != expected_id:
            raise SystemExit(f"FAIL {side}-batch-{batch}: bad evidence_id for {key}")
        if row.get("annotator_id") != f"ANN-{side}-{batch}":
            raise SystemExit(f"FAIL {side}-batch-{batch}: bad annotator_id {row.get('annotator_id')!r}")
        basis = str(row.get("basis", ""))
        if not (basis.startswith(expected_id + "：") or basis.startswith(expected_id + ":")):
            raise SystemExit(f"FAIL {side}-batch-{batch}: basis does not start with {expected_id}")
        reason = basis.split("：", 1)[-1] if "：" in basis else basis.split(":", 1)[-1]
        if len(reason.strip()) < 15:
            raise SystemExit(f"FAIL {side}-batch-{batch}: basis reason is too short")
        if basis in seen_basis:
            raise SystemExit(f"FAIL {side}-batch-{batch}: duplicate basis text")
        seen_basis.add(basis)
        if row.get("label") not in (0, 1, 2, 3):
            raise SystemExit(f"FAIL {side}-batch-{batch}: invalid label {row.get('label')!r}")


def merge(side: str) -> tuple[list[dict], list[dict]]:
    merged: list[dict] = []
    sessions: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()
    seen_basis: set[str] = set()
    for batch in BATCHES:
        path = PARTIAL / f"{side.lower()}-batch-{batch}.jsonl"
        if not path.exists():
            raise SystemExit(f"FAIL missing {path}")
        rows = read_jsonl(path)
        validate(rows, side, batch)
        for row in rows:
            key = (row["demand_pid"], row["candidate_pid"])
            if key in seen_pairs:
                raise SystemExit(f"FAIL duplicate pair across {side} batches: {key}")
            if row["basis"] in seen_basis:
                raise SystemExit(f"FAIL duplicate basis across {side} batches: {key}")
            seen_pairs.add(key)
            seen_basis.add(row["basis"])
        sessions.append(
            {
                "session_name": f"ann2-{side.lower()}-b{batch}",
                "annotator_id": f"ANN-{side}-{batch}",
                "batch": int(batch),
                "rows": len(rows),
                "path": f"data/annotation/raw/partial/{path.name}",
                "sha256": sha256(path),
                "bytes": path.stat().st_size,
                "completed_at_utc_from_mtime": datetime.fromtimestamp(
                    path.stat().st_mtime, tz=timezone.utc
                ).isoformat(),
            }
        )
        merged.extend(rows)
    if len(merged) != TOTAL:
        raise SystemExit(f"FAIL {side} merged rows {len(merged)} != {TOTAL}")
    return merged, sessions


def main() -> int:
    manifest_path = MATERIALS / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    a_rows, a_sessions = merge("A")
    b_rows, b_sessions = merge("B")
    RAW.mkdir(parents=True, exist_ok=True)
    for name, rows in (("annotator-a.jsonl", a_rows), ("annotator-b.jsonl", b_rows)):
        text = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
        (RAW / name).write_text(text, encoding="utf-8", newline="\n")

    adjudicator_path = RAW / "adjudicator.jsonl"
    if adjudicator_path.exists():
        adjudicator_rows = read_jsonl(adjudicator_path)
        adjudicator = {
            "session_name": "adjudicator-2182",
            "adjudicator_id": "ADJ-01",
            "rows": len(adjudicator_rows),
            "path": "data/annotation/raw/adjudicator.jsonl",
            "sha256": sha256(adjudicator_path),
            "bytes": adjudicator_path.stat().st_size,
            "completed_at_utc_from_mtime": datetime.fromtimestamp(
                adjudicator_path.stat().st_mtime, tz=timezone.utc
            ).isoformat(),
            "note": "Third independent session; packet contains only A!=B pairs.",
        }
    else:
        adjudicator = {"status": "pending"}

    sessions = {
        "method": "two independent annotation sessions per batch plus a third independent adjudication session",
        "materials": {
            "version": manifest["materials_version"],
            "manifest": "data/annotation/materials/manifest.json",
            "manifest_sha256": sha256(manifest_path),
            "batches": manifest["batches"],
            "demands": manifest["demands"],
            "pairs": manifest["pairs"],
            "unique_evidence": manifest["unique_evidence"],
            "excluded_pairs": manifest["excluded_pairs"],
        },
        "annotators": {"A": a_sessions, "B": b_sessions},
        "adjudicator": adjudicator,
        "timestamp_note": "completed_at_utc_from_mtime is the output file's last write time; the runner did not expose session start times, so this file does not claim session duration.",
    }
    SESSIONS.write_text(json.dumps(sessions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"A": len(a_rows), "B": len(b_rows), "sessions": str(SESSIONS)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
