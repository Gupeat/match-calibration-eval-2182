"""Build the third-party adjudication packet from two independent label sets."""
from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW = REPO_ROOT / "data" / "annotation" / "raw"
MATERIALS = REPO_ROOT / "data" / "annotation" / "materials"


def read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_labels(name: str) -> dict[tuple[str, str], int]:
    rows = read_jsonl(RAW / f"annotator-{name}.jsonl")
    labels: dict[tuple[str, str], int] = {}
    for row in rows:
        key = (row["demand_pid"], row["candidate_pid"])
        if key in labels:
            raise SystemExit(f"FAIL duplicate {name} label for {key}")
        if row["label"] not in (0, 1, 2, 3):
            raise SystemExit(f"FAIL invalid {name} label for {key}: {row['label']!r}")
        labels[key] = int(row["label"])
    if len(labels) != 4000:
        raise SystemExit(f"FAIL {name} covers {len(labels)} pairs, expected 4000")
    return labels


def load_materials() -> dict[tuple[str, str], tuple[str, str]]:
    pairs: dict[tuple[str, str], tuple[str, str]] = {}
    for path in sorted(MATERIALS.glob("batch-*.txt")):
        card = None
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("D") and "|" in line:
                card = line
                continue
            if line.startswith("C") and "|" in line and card:
                candidate_pid = line.split("|", 1)[0].strip()
                demand_pid = card.split("|", 1)[0].strip()
                pairs[(demand_pid, candidate_pid)] = (card, line)
    return pairs


def main() -> int:
    a = load_labels("a")
    b = load_labels("b")
    if set(a) != set(b):
        raise SystemExit("FAIL annotator pair sets differ")
    materials = load_materials()
    missing = set(a) - set(materials)
    if missing:
        raise SystemExit(f"FAIL materials missing {len(missing)} annotated pairs")
    disagreements = [(key, a[key], b[key]) for key in sorted(a) if a[key] != b[key]]
    if not disagreements:
        raise SystemExit("FAIL two annotators never disagree; independence is not demonstrated")
    with (RAW / "disagreements.jsonl").open("w", encoding="utf-8", newline="") as handle:
        for (demand_pid, candidate_pid), label_a, label_b in disagreements:
            handle.write(json.dumps({
                "demand_pid": demand_pid,
                "candidate_pid": candidate_pid,
                "label_a": label_a,
                "label_b": label_b,
            }, ensure_ascii=False) + "\n")
    by_demand: dict[str, list[tuple[str, str, int, int]]] = {}
    for (demand_pid, candidate_pid), label_a, label_b in disagreements:
        by_demand.setdefault(demand_pid, []).append((demand_pid, candidate_pid, label_a, label_b))
    lines = [
        "# 第三人裁决材料（仅包含 A/B 分歧对）",
        "# 每张卡下列出需要裁决的候选及 A/B 两个独立标注值；请按 docs/ANNOTATION-SPEC.md 给出最终 0/1/2/3。",
        "",
    ]
    for demand_pid in sorted(by_demand):
        card, _ = materials[by_demand[demand_pid][0][:2]]
        lines.append(card)
        for key in by_demand[demand_pid]:
            _, candidate_pid, label_a, label_b = key
            _, candidate_line = materials[(demand_pid, candidate_pid)]
            lines.append(candidate_line)
            lines.append(f"  A={label_a} B={label_b}")
        lines.append("")
    (RAW / "adjudication-materials.txt").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({
        "pairs": len(a),
        "disagreements": len(disagreements),
        "demands_in_packet": len(by_demand),
        "packet": str(RAW / "adjudication-materials.txt"),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
