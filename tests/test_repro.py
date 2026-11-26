"""The committed CSV must be reproducible byte-for-byte."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_generator_check_is_byte_identical():
    proc = subprocess.run(
        [sys.executable, "scripts/generate_eval_set.py", "--check"],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["check"] == "PASS"
    assert payload["rows"] == 4000
    assert payload["demand_cards"] == 200
    assert payload["kappa"]["kappa"] >= 0.60
