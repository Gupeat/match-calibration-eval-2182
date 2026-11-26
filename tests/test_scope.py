"""Scope guards: no UI, no monetary columns, no customer identity."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_no_frontend_delivery():
    assert not (REPO_ROOT / "src").exists()
    assert not (REPO_ROOT / "miniprogram").exists()
    assert not (REPO_ROOT / "app.json").exists()
    offenders = [
        path
        for path in REPO_ROOT.rglob("*")
        if path.is_file()
        and path.suffix in {".tsx", ".jsx", ".vue"}
        and ".git" not in path.parts
    ]
    assert offenders == []


def test_no_monetary_columns():
    pattern = re.compile(r"\b(amount|price|fee)\b", re.IGNORECASE)
    for relative in ("alembic/versions/0001_match_eval.py", "app/models.py"):
        text = (REPO_ROOT / relative).read_text(encoding="utf-8")
        assert pattern.search(text) is None, relative


def test_no_customer_or_platform_names():
    pattern = re.compile("Claw" + "Hunt|problems/2182", re.IGNORECASE)
    paths = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "pyproject.toml",
        *sorted((REPO_ROOT / "docs").glob("*.md")),
        *sorted((REPO_ROOT / "app").glob("*.py")),
        *sorted((REPO_ROOT / "scripts").glob("*.py")),
        *sorted((REPO_ROOT / "alembic" / "versions").glob("*.py")),
    ]
    for path in paths:
        assert pattern.search(path.read_text(encoding="utf-8")) is None, path
