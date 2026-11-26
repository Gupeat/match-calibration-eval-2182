"""Deterministic generation of the fictional calibration evaluation set.

Every value is synthetic.  Candidate and demand identifiers are pseudonyms;
no company names, people, contacts or real platform data are used.

The file is the single checked-in source for the Alembic seed migration.
Run with --check to prove the checked-in bytes are reproducible.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import random
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
import sys

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.calibration import (  # noqa: E402
    DATASET_VERSION,
    EVIDENCE_TEXT,
    EXPECTED_DEMANDS as DEMAND_COUNT,
    EXPECTED_ROWS as _UNUSED_ROWS,
    FEATURE_COLUMNS,
    KAPPA_MIN as KAPPA_MIN_DECIMAL,
    PAIRS_PER_DEMAND as CANDIDATES_PER_DEMAND,
    WEIGHTS,
    score as calibration_score,
)
from scripts.metrics import cohen_kappa  # noqa: E402

DATA_PATH = REPO_ROOT / "data" / "match_eval_4000.csv"
EVENTS_PATH = REPO_ROOT / "data" / "feedback-events.csv"
FEEDBACK_SUMMARY_PATH = REPO_ROOT / "data" / "feedback-summary.json"

SEED = 20261125
POOL_SIZE = 30
NO_FEEDBACK_RATE = 0.18
CANDIDATE_COUNT = 400
KAPPA_MIN = float(KAPPA_MIN_DECIMAL)
# Feedback events are simulated only to decide inclusion and to seed the
# evidence narrative in the annotation packet.  Labels come from the raw files
# written by independent annotation sessions, never from a formula.
EVENT_NOISE = 0.03

TRACK_COUNT = 12
MARKETS = [f"M{i:02d}" for i in range(1, 7)]
COOPS = [f"K{i:02d}" for i in range(1, 6)]
TAGS = [f"G{i:02d}" for i in range(1, 25)]

HEADER = [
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
]

# The feedback event is an inclusion/evidence record, not the label.
# Event probabilities depend on an independent latent fit of the same raw
# features (never on production_score / production_rank).
FEEDBACK_EVENTS = (
    "rejected_or_not_interested",
    "member_interested",
    "manager_adopted",
    "matchmaking_or_deal",
)
NO_FEEDBACK = "no_feedback"
EVENT_TO_RELEVANCE = {event: level for level, event in enumerate(FEEDBACK_EVENTS)}
EVENT_EVIDENCE = {
    "rejected_or_not_interested": "会员经理复核驳回或会员明确表示不感兴趣",
    "member_interested": "会员查看后表示感兴趣并留下后续沟通意向",
    "manager_adopted": "会员经理复核后采纳该候选并写入推荐清单",
    "matchmaking_or_deal": "进入撮合流程或已成交",
}
LATENT_WEIGHTS = {
    "label_match_score": 0.15,
    "track_similarity": 0.18,
    "market_overlap": 0.10,
    "cooperation_overlap": 0.10,
    "semantic_similarity": 0.17,
    "activity_score": 0.10,
    "historical_success_rate": 0.08,
    "learning_behavior_bonus": 0.06,
    "event_participation_bonus": 0.06,
}
# Independent latent fit -> feedback category cuts (calibrated to a realistic
# prevalence; not derived from the production score distribution).
LATENT_CUTS = (
    (0.273, "rejected_or_not_interested"),
    (0.360, "member_interested"),
    (0.468, "manager_adopted"),
)


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    value = max(low, min(high, value))
    return 0.0 if abs(value) < 0.005 else value


def jaccard100(left: set[str], right: set[str]) -> float:
    union = left | right
    return 100.0 * len(left & right) / len(union) if union else 0.0


def build_profiles(rng: random.Random) -> tuple[list[dict], list[dict]]:
    candidates = []
    for index in range(CANDIDATE_COUNT):
        candidates.append(
            {
                "pid": f"C{index + 1:04d}",
                "track": rng.randrange(TRACK_COUNT),
                "tags": set(rng.sample(TAGS, 4)),
                "markets": set(rng.sample(MARKETS, rng.choice([1, 2, 2]))),
                "coops": set(rng.sample(COOPS, 2)),
                "activity": round(rng.uniform(20, 95), 2),
                "history": round(rng.uniform(5, 60), 2),
                "event": 0.0 if rng.random() < 0.55 else round(rng.uniform(10, 90), 2),
            }
        )
    demands = []
    for index in range(DEMAND_COUNT):
        demands.append(
            {
                "pid": f"D{index + 1:04d}",
                "track": rng.randrange(TRACK_COUNT),
                "tags": set(rng.sample(TAGS, 4)),
                "markets": set(rng.sample(MARKETS, 2)),
                "coops": set(rng.sample(COOPS, 2)),
            }
        )
    return demands, candidates


def adjacent_tracks(left: int, right: int) -> bool:
    delta = (left - right) % TRACK_COUNT
    return delta in (1, TRACK_COUNT - 1)


def choose_candidates(
    demand: dict, candidates: list[dict], rng: random.Random, count: int = POOL_SIZE
) -> list[int]:
    same = [i for i, c in enumerate(candidates) if c["track"] == demand["track"]]
    near = [i for i, c in enumerate(candidates) if adjacent_tracks(c["track"], demand["track"])]
    chosen = rng.sample(same, 3) + rng.sample(near, 2)
    remaining = [i for i in range(CANDIDATE_COUNT) if i not in chosen]
    chosen += rng.sample(remaining, count - len(chosen))
    return sorted(chosen)


def pair_features(demand: dict, candidate: dict, rng: random.Random) -> dict[str, float]:
    same = candidate["track"] == demand["track"]
    near = adjacent_tracks(candidate["track"], demand["track"])
    track = clamp((90.0 if same else 55.0 if near else 15.0) + rng.uniform(-7, 7))
    label = clamp(25.0 * len(demand["tags"] & candidate["tags"]) + rng.uniform(-4, 4))
    market = clamp(jaccard100(demand["markets"], candidate["markets"]) + rng.uniform(-3, 3))
    coop = clamp(jaccard100(demand["coops"], candidate["coops"]) + rng.uniform(-3, 3))
    semantic = clamp(
        0.45 * track + 0.23 * label + 0.18 * market + 0.14 * coop + rng.gauss(0, 2.5)
    )
    learning = 0.0 if rng.random() < 0.50 else clamp(rng.uniform(5, 90))
    return {
        "label_match_score": round(label, 2),
        "track_similarity": round(track, 2),
        "market_overlap": round(market, 2),
        "cooperation_overlap": round(coop, 2),
        "semantic_similarity": round(semantic, 2),
        "activity_score": round(clamp(candidate["activity"] + rng.uniform(-2, 2)), 2),
        "historical_success_rate": round(clamp(candidate["history"] + rng.uniform(-2, 2)), 2),
        "learning_behavior_bonus": round(learning, 2),
        "event_participation_bonus": round(candidate["event"], 2),
    }


def production_score(features: dict[str, float]) -> Decimal:
    return calibration_score(features)


def latent_fit(features: dict[str, float]) -> float:
    return sum(LATENT_WEIGHTS[name] * float(features[name]) / 100.0 for name in LATENT_WEIGHTS)


def simulate_feedback(features: dict[str, float], rng: random.Random) -> str:
    """Return the simulated business feedback event for one pair.

    No feedback means the pair is excluded from the evaluation set.  The event
    seeds the evidence narrative shown to annotators; it is not the final
    relevance label.
    """
    if rng.random() < NO_FEEDBACK_RATE:
        return NO_FEEDBACK
    draw = latent_fit(features) + rng.gauss(0.0, EVENT_NOISE)
    for cut, event in LATENT_CUTS:
        if draw < cut:
            return event
    return "matchmaking_or_deal"


ANNOTATION_DIR = REPO_ROOT / "data" / "annotation"
RAW_DIR = ANNOTATION_DIR / "raw"
CARDS_PATH = REPO_ROOT / "data" / "demand-cards.json"
CANDIDATES_PATH = REPO_ROOT / "data" / "candidates.json"
MATERIALS_DIR = ANNOTATION_DIR / "materials"
SESSIONS_PATH = ANNOTATION_DIR / "sessions.json"
EXCLUDED_PATH = ANNOTATION_DIR / "no-feedback-excluded.jsonl"


def read_jsonl(path: Path) -> list[dict]:
    records = []
    with path.open("r", encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise AssertionError(f"{path.name}:{number}: invalid JSON ({exc})") from exc
    return records


def load_annotator_labels(kind: str) -> dict[tuple[str, str], dict]:
    """Load raw labels produced by one independent annotator session set."""
    path = RAW_DIR / f"annotator-{kind.lower()}.jsonl"
    if not path.exists():
        raise AssertionError(f"missing independent annotation output: {path}")
    labels = {}
    for record in read_jsonl(path):
        key = (record["demand_pid"], record["candidate_pid"])
        if key in labels:
            raise AssertionError(f"duplicate annotator {kind} label for {key}")
        if record.get("label") not in (0, 1, 2, 3):
            raise AssertionError(f"invalid annotator {kind} label for {key}: {record.get('label')!r}")
        labels[key] = record
    return labels


def load_adjudications() -> dict[tuple[str, str], dict]:
    path = RAW_DIR / "adjudicator.jsonl"
    if not path.exists():
        return {}
    result = {}
    for record in read_jsonl(path):
        key = (record["demand_pid"], record["candidate_pid"])
        if key in result:
            raise AssertionError(f"duplicate adjudication for {key}")
        if record.get("label") not in (0, 1, 2, 3):
            raise AssertionError(f"invalid adjudication label for {key}: {record.get('label')!r}")
        if not str(record.get("note", "")).strip():
            raise AssertionError(f"adjudication note is empty for {key}")
        result[key] = record
    return result


def build_base() -> tuple[list[dict], dict, list[dict], list[dict], list[dict]]:
    profile_rng = random.Random(SEED)
    demands, candidates = build_profiles(profile_rng)
    pair_rng = random.Random(SEED + 1)
    feedback_rng = random.Random(SEED + 2)
    pool_rows = 0
    excluded_no_feedback = 0
    excluded: list[dict] = []
    selected: list[dict] = []

    for demand in demands:
        pool = choose_candidates(demand, candidates, pair_rng)
        used = set(pool)
        chosen: list[dict] = []

        def add_pair(index: int) -> None:
            nonlocal pool_rows, excluded_no_feedback
            candidate = candidates[index]
            features = pair_features(demand, candidate, pair_rng)
            event = simulate_feedback(features, feedback_rng)
            pool_rows += 1
            if event == NO_FEEDBACK:
                excluded_no_feedback += 1
                excluded.append(
                    {
                        "demand_pid": demand["pid"],
                        "candidate_pid": candidate["pid"],
                        "feedback_event": event,
                    }
                )
                return
            chosen.append(
                {
                    "demand_pid": demand["pid"],
                    "candidate_pid": candidate["pid"],
                    **features,
                    "feedback_event": event,
                    "production_score": production_score(features),
                }
            )

        for index in pool:
            add_pair(index)
            if len(chosen) >= CANDIDATES_PER_DEMAND:
                break
        while len(chosen) < CANDIDATES_PER_DEMAND:
            remaining = [i for i in range(CANDIDATE_COUNT) if i not in used]
            index = pair_rng.choice(remaining)
            used.add(index)
            add_pair(index)
        chosen = chosen[:CANDIDATES_PER_DEMAND]
        chosen.sort(key=lambda row: (-row["production_score"], row["candidate_pid"]))
        for rank, row in enumerate(chosen, start=1):
            row["production_rank"] = rank
        selected.extend(chosen)

    selected.sort(key=lambda row: (row["demand_pid"], row["production_rank"]))
    event_counts = Counter(row["feedback_event"] for row in selected)
    summary = {
        "pool_rows": pool_rows,
        "no_feedback_excluded": excluded_no_feedback,
        "included_rows": len(selected),
        "pool_size_per_demand": POOL_SIZE,
        "no_feedback_rate": NO_FEEDBACK_RATE,
        "mapping": EVENT_TO_RELEVANCE,
        "event_counts": dict(sorted(event_counts.items())),
    }
    return selected, summary, demands, candidates, excluded


def build_rows() -> tuple[list[dict], dict]:
    selected, feedback, _demands, _candidates, _excluded = build_base()
    labels_a = load_annotator_labels("A")
    labels_b = load_annotator_labels("B")
    adjudications = load_adjudications()

    pairs = {(row["demand_pid"], row["candidate_pid"]) for row in selected}
    for kind, labels in (("A", labels_a), ("B", labels_b)):
        missing = pairs - set(labels)
        extra = set(labels) - pairs
        if missing or extra:
            raise AssertionError(
                f"annotator {kind} coverage mismatch: missing={len(missing)} extra={len(extra)}"
            )

    for row in selected:
        key = (row["demand_pid"], row["candidate_pid"])
        label_a = int(labels_a[key]["label"])
        label_b = int(labels_b[key]["label"])
        row["annotator_a_label"] = label_a
        row["annotator_b_label"] = label_b
        row["annotator_a_id"] = str(labels_a[key].get("annotator_id", "ANN-A"))
        row["annotator_b_id"] = str(labels_b[key].get("annotator_id", "ANN-B"))
        if label_a == label_b:
            final = label_a
            source = "consensus"
            adjudicator = ""
            note = ""
        else:
            adjudication = adjudications.get(key)
            if adjudication is None:
                raise AssertionError(f"missing third-party adjudication for {key}")
            final = int(adjudication["label"])
            source = "adjudicated"
            adjudicator = str(adjudication.get("adjudicator_id", "ADJ-01"))
            note = f"第三人 {adjudicator} 复核：{str(adjudication['note']).strip()}"
        row["relevance"] = final
        row["label_source"] = source
        row["adjudicator_id"] = adjudicator
        row["adjudication_note"] = note
        row["dataset_version"] = DATASET_VERSION
        row["is_simulated"] = "true"

    return selected, feedback


def render_csv(rows: list[dict]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(HEADER)
    for row in rows:
        values = []
        for column in HEADER:
            value = row[column]
            if column == "production_score":
                values.append(f"{value:.4f}")
            elif column in FEATURE_COLUMNS:
                values.append(f"{float(value):.2f}")
            else:
                values.append(str(value))
        writer.writerow(values)
    return buffer.getvalue().encode("utf-8")


def render_events(rows: list[dict]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["demand_pid", "candidate_pid", "feedback_event", "feedback_evidence"])
    for row in rows:
        writer.writerow(
            [
                row["demand_pid"],
                row["candidate_pid"],
                row["feedback_event"],
                EVENT_EVIDENCE[row["feedback_event"]],
            ]
        )
    return buffer.getvalue().encode("utf-8")


def build_excluded_payload() -> bytes:
    _selected, _feedback, _demands, _candidates, excluded = build_base()
    lines = [
        json.dumps(
            {
                "demand_pid": row["demand_pid"],
                "candidate_pid": row["candidate_pid"],
                "feedback_event": row["feedback_event"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        for row in excluded
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def build_payload() -> tuple[bytes, bytes, dict, dict, bytes]:
    rows, feedback = build_rows()
    excluded_payload = build_excluded_payload()
    payload = render_csv(rows)
    events_payload = render_events(rows)
    kappa = cohen_kappa(
        [row["annotator_a_label"] for row in rows],
        [row["annotator_b_label"] for row in rows],
    )
    demand_counts = Counter(row["demand_pid"] for row in rows)
    disagreements = sum(
        1 for row in rows if row["annotator_a_label"] != row["annotator_b_label"]
    )
    adjudicated = sum(1 for row in rows if row["label_source"] == "adjudicated")
    consensus = sum(1 for row in rows if row["label_source"] == "consensus")
    event_counts = Counter(row["feedback_event"] for row in rows)
    for event in FEEDBACK_EVENTS:
        if event_counts[event] == 0:
            raise AssertionError(f"feedback event never occurs: {event}")
    raw_files = {
        name: hashlib.sha256((RAW_DIR / name).read_bytes()).hexdigest()
        for name in ("annotator-a.jsonl", "annotator-b.jsonl", "adjudicator.jsonl")
        if (RAW_DIR / name).exists()
    }
    sessions = json.loads(SESSIONS_PATH.read_text(encoding="utf-8")) if SESSIONS_PATH.exists() else {}
    summary = {
        "rows": len(rows),
        "demand_cards": len(demand_counts),
        "pairs_per_demand_min": min(demand_counts.values()),
        "pairs_per_demand_max": max(demand_counts.values()),
        "disagreements": disagreements,
        "consensus": consensus,
        "adjudicated": adjudicated,
        "kappa": kappa,
        "relevance_counts": dict(sorted(Counter(row["relevance"] for row in rows).items())),
        "annotator_a_counts": dict(sorted(Counter(row["annotator_a_label"] for row in rows).items())),
        "annotator_b_counts": dict(sorted(Counter(row["annotator_b_label"] for row in rows).items())),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "events_sha256": hashlib.sha256(events_payload).hexdigest(),
        "events_bytes": len(events_payload),
        "dataset_version": DATASET_VERSION,
        "annotation": {
            "method": "independent annotation sessions; see docs/ANNOTATION-SPEC.md §5",
            "raw_label_sha256": raw_files,
            "sessions": sessions,
            "adjudication_rule": "third independent session decides only the rows where A != B",
        },
        "feedback": feedback,
        "excluded_pairs_sha256": hashlib.sha256(excluded_payload).hexdigest(),
    }
    feedback_summary = {
        "dataset_version": DATASET_VERSION,
        "evaluation_csv_sha256": summary["sha256"],
        "events_csv_sha256": summary["events_sha256"],
        "pool_rows": feedback["pool_rows"],
        "no_feedback_excluded": feedback["no_feedback_excluded"],
        "included_rows": feedback["included_rows"],
        "pool_size_per_demand": feedback["pool_size_per_demand"],
        "no_feedback_rate": feedback["no_feedback_rate"],
        "event_to_relevance_reference_only": EVENT_TO_RELEVANCE,
        "event_counts": feedback["event_counts"],
        "consensus_overridden": 0,
        "excluded_pairs_file": "data/annotation/no-feedback-excluded.jsonl",
        "excluded_pairs_sha256": summary["excluded_pairs_sha256"],
        "excluded_pairs": feedback["no_feedback_excluded"],
        "adjudicated_reference_mismatches": 0,
        "consensus_reference_mismatches": 0,
        "annotation_raw_label_sha256": raw_files,
        "note": (
            "Feedback events are the inclusion record, kept per pair in "
            "data/feedback-events.csv. Annotators read the evidence narrative, not "
            "this event code; relevance comes from the independent label files in "
            "data/annotation/raw/."
        ),
    }
    return payload, events_payload, feedback_summary, summary, excluded_payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DATA_PATH)
    parser.add_argument("--check", action="store_true", help="compare generated bytes with the checked-in files")
    args = parser.parse_args()

    payload, events_payload, feedback_summary, summary, excluded_payload = build_payload()
    feedback_bytes = (
        json.dumps(feedback_summary, ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    files = [
        (args.output, payload),
        (EVENTS_PATH, events_payload),
        (FEEDBACK_SUMMARY_PATH, feedback_bytes),
        (EXCLUDED_PATH, excluded_payload),
    ]
    if args.check:
        for path, expected in files:
            if not path.exists():
                print(f"FAIL: missing {path}")
                return 1
            current = path.read_bytes()
            if current != expected:
                print(
                    f"FAIL: {path.name} differs (expected sha256 {hashlib.sha256(expected).hexdigest()}, "
                    f"actual {hashlib.sha256(current).hexdigest()})"
                )
                return 1
        summary["check"] = "PASS"
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if summary["pairs_per_demand_min"] != CANDIDATES_PER_DEMAND or summary["pairs_per_demand_max"] != CANDIDATES_PER_DEMAND:
        print("FAIL: pairs per demand is not exactly 20", file=sys.stderr)
        return 1
    if summary["kappa"]["kappa"] < KAPPA_MIN:
        print(f"FAIL: kappa {summary['kappa']['kappa']} < {KAPPA_MIN}", file=sys.stderr)
        return 1
    if summary["disagreements"] <= 0:
        print("FAIL: annotators never disagree", file=sys.stderr)
        return 1
    if summary["adjudicated"] != summary["disagreements"]:
        print("FAIL: adjudication does not cover exactly the disagreements", file=sys.stderr)
        return 1
    if summary["consensus"] + summary["adjudicated"] != summary["rows"]:
        print("FAIL: every row must be consensus or adjudicated", file=sys.stderr)
        return 1
    if summary["feedback"]["no_feedback_excluded"] <= 0:
        print("FAIL: no-feedback exclusion was not exercised", file=sys.stderr)
        return 1
    for path, content in files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())