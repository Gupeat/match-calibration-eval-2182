"""Cohen's kappa for the two raw annotation columns."""
from __future__ import annotations

from collections import Counter
from typing import Sequence


def cohen_kappa(labels_a: Sequence[int], labels_b: Sequence[int], categories: int = 4) -> dict:
    """Unweighted Cohen's kappa; both vectors are raw per-rater labels."""
    n = len(labels_a)
    if n == 0 or n != len(labels_b):
        raise ValueError("label vectors must be non-empty and of equal length")
    for value in (*labels_a, *labels_b):
        if value not in range(categories):
            raise ValueError(f"label {value!r} is outside 0..{categories - 1}")
    agreements = sum(1 for a, b in zip(labels_a, labels_b) if a == b)
    observed = agreements / n
    counts_a = Counter(labels_a)
    counts_b = Counter(labels_b)
    expected = sum(counts_a[k] * counts_b[k] for k in range(categories)) / (n * n)
    kappa = (observed - expected) / (1 - expected) if expected != 1 else 1.0
    return {
        "n": n,
        "agreements": agreements,
        "disagreements": n - agreements,
        "observed_agreement": round(observed, 6),
        "expected_agreement": round(expected, 6),
        "kappa": round(kappa, 6),
        "counts_a": {k: counts_a.get(k, 0) for k in range(categories)},
        "counts_b": {k: counts_b.get(k, 0) for k in range(categories)},
    }
