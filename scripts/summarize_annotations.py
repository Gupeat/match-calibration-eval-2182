"""Summarize independent annotations and write data/annotation/annotation-summary.json."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW = REPO_ROOT / "data" / "annotation" / "raw"
OUT = REPO_ROOT / "data" / "annotation" / "annotation-summary.json"


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def cohen_kappa(a: dict[tuple[str, str], int], b: dict[tuple[str, str], int]) -> tuple[float, float, float, int]:
    if set(a) != set(b) or not a:
        raise SystemExit("FAIL annotator pair sets differ or are empty")
    keys = sorted(a)
    labels = (0, 1, 2, 3)
    agree = sum(1 for key in keys if a[key] == b[key])
    observed = agree / len(keys)
    expected = sum((sum(1 for k in keys if a[k] == v) / len(keys)) * (sum(1 for k in keys if b[k] == v) / len(keys)) for v in labels)
    kappa = (observed - expected) / (1 - expected)
    return kappa, observed, expected, agree


def main() -> int:
    a = {(row["demand_pid"], row["candidate_pid"]): int(row["label"]) for row in read_jsonl(RAW / "annotator-a.jsonl")}
    b = {(row["demand_pid"], row["candidate_pid"]): int(row["label"]) for row in read_jsonl(RAW / "annotator-b.jsonl")}
    kappa, observed, expected, agree = cohen_kappa(a, b)
    disagreements = sum(1 for key in a if a[key] != b[key])
    adjudications = {(row["demand_pid"], row["candidate_pid"]): int(row["label"]) for row in read_jsonl(RAW / "adjudicator.jsonl")}
    if disagreements and set(adjudications) != {key for key in a if a[key] != b[key]}:
        raise SystemExit("FAIL adjudication coverage does not equal disagreements")
    raw_sha256 = {
        name: hashlib.sha256((RAW / name).read_bytes()).hexdigest()
        for name in ("annotator-a.jsonl", "annotator-b.jsonl", "adjudicator.jsonl", "disagreements.jsonl")
        if (RAW / name).exists()
    }
    sessions_path = REPO_ROOT / "data" / "annotation" / "sessions.json"
    sessions = json.loads(sessions_path.read_text(encoding="utf-8")) if sessions_path.exists() else {}
    summary = {
        "rows": len(a),
        "demand_cards": len({key[0] for key in a}),
        "kappa": round(kappa, 6),
        "observed_agreement": round(observed, 6),
        "expected_agreement": round(expected, 6),
        "agree": agree,
        "disagreements": disagreements,
        "adjudicated": len(adjudications),
        "label_counts_a": {str(k): v for k, v in sorted(Counter(a.values()).items())},
        "label_counts_b": {str(k): v for k, v in sorted(Counter(b.values()).items())},
        "label_counts_final": {str(k): v for k, v in sorted(Counter(adjudications.get(key, a[key]) if a[key] != b[key] else a[key] for key in a).items())},
        "raw_sha256": raw_sha256,
        "sessions": sessions,
        "method": "two independent annotation sessions plus a third independent adjudication session",
    }
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"kappa": summary["kappa"], "disagreements": disagreements, "adjudicated": len(adjudications), "out": str(OUT)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
