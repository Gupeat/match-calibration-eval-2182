"""Single published definition of the calibration score and label contract."""
from __future__ import annotations

from decimal import Decimal
from typing import Mapping

FEATURE_COLUMNS = (
    "label_match_score",
    "track_similarity",
    "market_overlap",
    "cooperation_overlap",
    "semantic_similarity",
    "activity_score",
    "historical_success_rate",
    "learning_behavior_bonus",
    "event_participation_bonus",
)

WEIGHTS = {
    "label_match_score": Decimal("0.18"),
    "track_similarity": Decimal("0.14"),
    "market_overlap": Decimal("0.10"),
    "cooperation_overlap": Decimal("0.10"),
    "semantic_similarity": Decimal("0.16"),
    "activity_score": Decimal("0.10"),
    "historical_success_rate": Decimal("0.12"),
    "learning_behavior_bonus": Decimal("0.05"),
    "event_participation_bonus": Decimal("0.05"),
}

KAPPA_MIN = Decimal("0.60")
EXPECTED_ROWS = 4000
EXPECTED_DEMANDS = 200
PAIRS_PER_DEMAND = 20
DATASET_VERSION = "sim-calib-1"

EVIDENCE_TEXT = {
    3: "进入撮合/成交",
    2: "会员经理复核采纳",
    1: "会员表示感兴趣",
    0: "复核驳回或会员不感兴趣",
}

LABEL_SOURCES = ("consensus", "adjudicated")


def score(features: Mapping[str, object]) -> Decimal:
    """Recompute production_score from the nine feature values.

    Feature values have two decimals and weights have two decimals, so the
    weighted sum always has exactly four decimals and needs no rounding.
    """
    total = Decimal("0.0000")
    for column in FEATURE_COLUMNS:
        total += Decimal(str(features[column])) * WEIGHTS[column]
    return total.quantize(Decimal("0.0001"))


assert sum(WEIGHTS.values(), Decimal("0")) == Decimal("1.00")
