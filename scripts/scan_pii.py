#!/usr/bin/env python3
"""Scan the fictional evaluation data and documentation for real PII.

The scanner is deliberately narrow: it looks for concrete identifiers that
would make the dataset non-fictional.  It reports file hashes and sizes so the
acceptance log can pin the exact bytes that were scanned.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".toml",
    ".ini",
    ".cfg",
    ".csv",
    ".json",
    ".txt",
    ".yaml",
    ".yml",
    ".mako",
    ".sha256",
}
SKIP_DIRS = {".git", ".pytest_cache", "__pycache__", "node_modules", ".mypy_cache", ".ruff_cache"}
# These files define or exercise the detector itself.  Scanning their own
# synthetic strings would report the detector's test fixtures as PII; the gate
# still scans every other delivered text file.
SCAN_EXCLUDE = {
    "scripts/scan_pii.py": "contains the detector regex literals",
    "tests/test_pii.py": "contains synthetic detector fixtures",
    "scripts/negative_probe.py": "contains a synthetic detector fixture",
    "artifacts/pii-scan.json": "generated scanner output; may quote its own findings",
    "artifacts/steps.json": "generated execution log; may quote scanner output",
}


def iter_text_files() -> list[Path]:
    paths = []
    for path in sorted(REPO_ROOT.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(REPO_ROOT).as_posix()
        if any(part in SKIP_DIRS for part in path.relative_to(REPO_ROOT).parts):
            continue
        if relative in SCAN_EXCLUDE:
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name in {".gitignore", "MANIFEST.sha256"}:
            paths.append(path)
    return paths


DEFAULT_PATHS = iter_text_files()

PATTERNS = {
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "mobile_cn": re.compile(r"(?<![0-9A-Za-z])1[3-9]\d{9}(?![0-9A-Za-z])"),
    "landline_cn": re.compile(r"(?<![0-9A-Za-z])0[1-9]\d{1,2}-?\d{7,8}(?![0-9A-Za-z])"),
    "national_id": re.compile(r"(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])"),
    "enterprise_suffix": re.compile(
        r"[\u4e00-\u9fffA-Za-z0-9（）()·\-]{2,40}"
        r"(?:有限公司|股份有限公司|有限责任公司|集团|Inc\.?|Ltd\.?|LLC|Corp\.?)"
    ),
    "url": re.compile(r"https?://[^\s\"'<>]+|www\.[^\s\"'<>]+", re.IGNORECASE),
    "windows_absolute_path": re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/](?:[^\\/\s]+[\\/])*[^\\/\s]*"),
    "unix_absolute_home": re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/"),
    "github_token": re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    "github_pat": re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    "openai_key": re.compile(r"sk-[A-Za-z0-9]{20,}"),
    "aws_key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "slack_token": re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
}


def scan_text(text: str, source: str = "<memory>") -> list[dict]:
    findings: list[dict] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in PATTERNS.items():
            for match in pattern.finditer(line):
                findings.append(
                    {
                        "kind": kind,
                        "source": source,
                        "line": line_number,
                        "match": match.group(0)[:120],
                    }
                )
    return findings


def scan_file(path: Path) -> dict:
    data = path.read_bytes()
    text = data.decode("utf-8")
    return {
        "path": path.relative_to(REPO_ROOT).as_posix(),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "findings": scan_text(text, path.relative_to(REPO_ROOT).as_posix()),
    }


def scan_paths(paths: list[Path]) -> dict:
    files: list[dict] = []
    missing: list[str] = []
    for path in paths:
        if not path.is_file():
            missing.append(str(path.name))
            continue
        files.append(scan_file(path))
    findings = [finding for item in files for finding in item["findings"]]
    return {
        "status": "FAIL" if (findings or missing) else "PASS",
        "files": files,
        "missing": missing,
        "findings_count": len(findings),
        "findings": findings,
        "excluded": [
            {"path": path, "reason": reason}
            for path, reason in sorted(SCAN_EXCLUDE.items())
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path, help="files to scan (default: every delivered text file)")
    parser.add_argument("--json", type=Path, help="write the report to this path")
    args = parser.parse_args(argv)
    paths = args.paths or DEFAULT_PATHS
    result = scan_paths(paths)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())