# Acceptance Report

- Final status: **PASS**
- Started: 2026-11-26T14:04:38+00:00
- Finished: 2026-11-26T14:05:58+00:00
- Started record: artifacts/acceptance-started.json (sha256 acb3b6d37f0491e3cad749ba3523c0041f2a5b23ed0c064a03ce17019b478f98)
- Dataset and annotations are synthetic; this is not human annotation.

## Environment

- Python: 3.12.14
- PostgreSQL server_version: 16.2
- Alembic revision: 0001_match_eval

## Checks

| Check | Exit code | Result | Seconds |
|---|---:|---|---:|
| environment | 0 | PASS | 0.0 |
| migration_upgrade | 0 | PASS | 2.408 |
| generator_repro | 0 | PASS | 0.84 |
| feedback_consistency | 0 | PASS | 0.334 |
| pytest | 0 | PASS | 50.68 |
| kappa_recompute | 0 | PASS | 0.893 |
| validator | 0 | PASS | 3.073 |
| negative_probes | 0 | PASS | 13.859 |
| annotation_spec | 0 | PASS | 0.179 |
| pii_scan | 0 | PASS | 1.227 |

## Dataset and annotation

- Rows: 4000
- Demand cards: 200
- Pairs per demand: {20: 200}
- Feature columns: 9 / 9
- Label sources: {'adjudicated': 25, 'consensus': 3975}
- Relevance distribution: {'0': 1730, '1': 1217, '2': 782, '3': 271}
- Cohen's kappa (raw two label columns): 0.990765 (threshold 0.6, passed=True)
- Disagreements adjudicated: 25 / 25
- Annotation spec examples: 12 positive + 12 negative; per level {'0': {'positive': 3, 'negative': 3}, '1': {'positive': 3, 'negative': 3}, '2': {'positive': 3, 'negative': 3}, '3': {'positive': 3, 'negative': 3}}
- PII scan: PASS with 0 findings
- Negative probes: PASS with 6 validator-rejection cases
- Feedback truth: PASS; included rows 4000, no-feedback excluded 922

## Evidence

Every evidence file is listed with sha256, size and modification time in artifacts/evidence-manifest.json.

## Reproduce

~~~sh
python -m pip install -e .[test]
python scripts/run_acceptance.py
~~~

The runner starts a temporary PostgreSQL 16 and removes it afterwards; it never publishes.
