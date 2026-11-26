"""Annotation spec must contain exactly the requested example matrix."""
from __future__ import annotations

from pathlib import Path

from scripts.check_spec import SPEC_PATH, check_spec, parse_spec


def test_spec_has_twelve_positive_and_twelve_negative():
    result = check_spec()
    assert result["status"] == "PASS", result["errors"]
    assert result["positive"] == 12
    assert result["negative"] == 12
    assert result["examples"] == 24
    for level in "0123":
        assert result["per_level"][level] == {"positive": 3, "negative": 3}


def test_spec_parser_rejects_missing_negative_reason():
    text = SPEC_PATH.read_text(encoding="utf-8")
    broken = text.replace("- 不是 3 级的原因：3 级需要撮合或成交证据，无反馈没有任何证据。", "", 1)
    examples, errors = parse_spec(broken)
    assert len(examples) == 24
    assert any("negative example needs" in error for error in errors)


def test_spec_states_independent_ai_annotation():
    text = Path(SPEC_PATH).read_text(encoding="utf-8")
    assert "不是真人标注" in text
    assert "模拟" in text
    assert "Cohen" in text
