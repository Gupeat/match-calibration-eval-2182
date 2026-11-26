#!/usr/bin/env python3
"""Validate the annotation spec and count its positive/negative examples."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.scan_pii import scan_paths  # noqa: E402

SPEC_PATH = REPO_ROOT / "docs" / "ANNOTATION-SPEC.md"
HEADING = re.compile(r"^####\s+([PN])([0-3])-(\d+)\s+(.+?)\s*$")
FIELD = re.compile(r"^-\s*(场景|观测证据|判定|边界说明|不是\s*(\d)\s*级的原因)[:：]\s*(.+?)\s*$")
VALID_JUDGEMENTS = {"0", "1", "2", "3", "不入集"}


def parse_spec(text: str) -> tuple[list[dict], list[str]]:
    examples: list[dict] = []
    errors: list[str] = []
    current: dict | None = None
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            if current:
                examples.append(current)
            polarity, level, number, title = heading.groups()
            current = {
                "id": f"{polarity}{level}-{number}",
                "polarity": polarity,
                "level": int(level),
                "title": title,
                "fields": {},
            }
            continue
        if current is not None:
            field = FIELD.match(line)
            if field:
                key = "reason" if field.group(2) else field.group(1)
                current["fields"][key] = field.group(3)
    if current:
        examples.append(current)

    seen: set[str] = set()
    for example in examples:
        if example["id"] in seen:
            errors.append(f"duplicate example id {example['id']}")
        seen.add(example["id"])
        for key in ("场景", "观测证据", "判定", "边界说明"):
            if not example["fields"].get(key):
                errors.append(f"{example['id']}: missing field {key}")
        judgement = example["fields"].get("判定")
        if judgement not in VALID_JUDGEMENTS:
            errors.append(f"{example['id']}: invalid judgement {judgement!r}")
        if example["polarity"] == "P":
            if judgement != str(example["level"]):
                errors.append(f"{example['id']}: positive example must be judged {example['level']}")
        else:
            if judgement == str(example["level"]):
                errors.append(f"{example['id']}: negative example must not be judged {example['level']}")
            if not example["fields"].get("reason"):
                errors.append(f"{example['id']}: negative example needs '不是 N 级的原因'")
    return examples, errors


def check_spec(path: Path = SPEC_PATH) -> dict:
    data = path.read_bytes()
    text = data.decode("utf-8")
    examples, errors = parse_spec(text)
    positive = [e for e in examples if e["polarity"] == "P"]
    negative = [e for e in examples if e["polarity"] == "N"]
    per_level = {}
    for level in range(4):
        per_level[str(level)] = {
            "positive": sum(1 for e in positive if e["level"] == level),
            "negative": sum(1 for e in negative if e["level"] == level),
        }
    if len(positive) != 12:
        errors.append(f"expected 12 positive examples, found {len(positive)}")
    if len(negative) != 12:
        errors.append(f"expected 12 negative examples, found {len(negative)}")
    for level, counts in per_level.items():
        if counts["positive"] != 3 or counts["negative"] != 3:
            errors.append(f"level {level}: expected 3 positive + 3 negative, found {counts}")

    disclaimer = "不是真人标注"
    if disclaimer not in text:
        errors.append(f"spec must state '{disclaimer}'")
    for required in ("模拟", "Cohen", "0.60"):
        if required not in text:
            errors.append(f"spec missing required text: {required}")

    pii = scan_paths([path])
    if pii["status"] != "PASS":
        errors.append(f"spec PII scan failed: {pii['findings'][:3]}")
    return {
        "status": "PASS" if not errors else "FAIL",
        "path": path.relative_to(REPO_ROOT).as_posix(),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "positive": len(positive),
        "negative": len(negative),
        "examples": len(examples),
        "per_level": per_level,
        "errors": errors,
        "counted_examples": [e["id"] for e in examples],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, help="write the report to this path")
    args = parser.parse_args(argv)
    result = check_spec()
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
