"""Create calib.match_eval and load the fictional 4000-pair evaluation set.

Revision ID: 0001_match_eval
Revises:
Create Date: 2026-11-25

The seed file is checked in at data/match_eval_4000.csv and is produced by
scripts/generate_eval_set.py.  The migration deliberately fails unless the
table receives exactly 200 demand cards x 20 candidates = 4000 rows.
"""
from __future__ import annotations

import csv
import uuid
from decimal import Decimal
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0001_match_eval"
down_revision = None
branch_labels = None
depends_on = None

DATA_FILE = Path(__file__).resolve().parents[2] / "data" / "match_eval_4000.csv"
ORG_ID = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
SITE_ID = uuid.UUID("00000000-0000-4000-8000-0000000000a2")
CREATED_BY = uuid.UUID("00000000-0000-4000-8000-0000000000a3")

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

FEATURE_RANGE_SQL = " AND ".join(
    f"{column} >= 0 AND {column} <= 100" for column in FEATURE_COLUMNS
)


def _nullable(value: str) -> str | None:
    value = value.strip()
    return value or None


def _records():
    if not DATA_FILE.exists():
        raise RuntimeError(f"seed file is missing: {DATA_FILE}")
    with DATA_FILE.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != HEADER:
            raise RuntimeError(f"unexpected seed header: {reader.fieldnames}")
        for row in reader:
            record = {
                "org_id": ORG_ID,
                "site_id": SITE_ID,
                "created_by": CREATED_BY,
                "demand_pid": row["demand_pid"],
                "candidate_pid": row["candidate_pid"],
                "production_score": Decimal(row["production_score"]),
                "production_rank": int(row["production_rank"]),
                "annotator_a_label": int(row["annotator_a_label"]),
                "annotator_b_label": int(row["annotator_b_label"]),
                "relevance": int(row["relevance"]),
                "label_source": row["label_source"],
                "annotator_a_id": row["annotator_a_id"],
                "annotator_b_id": row["annotator_b_id"],
                "adjudicator_id": _nullable(row["adjudicator_id"]),
                "adjudication_note": _nullable(row["adjudication_note"]),
                "dataset_version": row["dataset_version"],
                "is_simulated": row["is_simulated"].lower() == "true",
            }
            for column in FEATURE_COLUMNS:
                record[column] = Decimal(row[column])
            yield record


def _verify_seed(bind: sa.Connection) -> None:
    version = bind.execute(sa.text("SHOW server_version")).scalar_one()
    if not str(version).startswith("16."):
        raise RuntimeError(f"PostgreSQL 16 is required, connected to {version}")
    count = bind.execute(sa.text("SELECT count(*) FROM calib.match_eval")).scalar_one()
    if count != 4000:
        raise RuntimeError(f"expected 4000 rows, loaded {count}")
    demands = bind.execute(
        sa.text("SELECT count(DISTINCT demand_pid) FROM calib.match_eval")
    ).scalar_one()
    if demands != 200:
        raise RuntimeError(f"expected 200 demand cards, found {demands}")
    bad_groups = bind.execute(
        sa.text(
            "SELECT count(*) FROM ("
            "  SELECT demand_pid FROM calib.match_eval GROUP BY demand_pid"
            "  HAVING count(*) <> 20"
            ") AS bad"
        )
    ).scalar_one()
    if bad_groups != 0:
        raise RuntimeError(f"{bad_groups} demand cards do not have exactly 20 candidates")
    bad_ranks = bind.execute(
        sa.text(
            "SELECT count(*) FROM ("
            "  SELECT demand_pid FROM calib.match_eval GROUP BY demand_pid"
            "  HAVING count(DISTINCT production_rank) <> 20"
            ") AS bad"
        )
    ).scalar_one()
    if bad_ranks != 0:
        raise RuntimeError(f"{bad_ranks} demand cards have duplicate/missing ranks")
    decimals = bind.execute(
        sa.text(
            "SELECT count(*) FROM calib.match_eval "
            "WHERE production_score <> round(production_score, 4)"
        )
    ).scalar_one()
    if decimals != 0:
        raise RuntimeError(f"{decimals} production_score values have more than 4 decimals")


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS calib")
    op.create_table(
        "match_eval",
        sa.Column(
            "id",
            UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("org_id", UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_by", UUID(as_uuid=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("demand_pid", sa.String(16), nullable=False),
        sa.Column("candidate_pid", sa.String(16), nullable=False),
        sa.Column("label_match_score", sa.Numeric(5, 2), nullable=False),
        sa.Column("track_similarity", sa.Numeric(5, 2), nullable=False),
        sa.Column("market_overlap", sa.Numeric(5, 2), nullable=False),
        sa.Column("cooperation_overlap", sa.Numeric(5, 2), nullable=False),
        sa.Column("semantic_similarity", sa.Numeric(5, 2), nullable=False),
        sa.Column("activity_score", sa.Numeric(5, 2), nullable=False),
        sa.Column("historical_success_rate", sa.Numeric(5, 2), nullable=False),
        sa.Column("learning_behavior_bonus", sa.Numeric(5, 2), nullable=False),
        sa.Column("event_participation_bonus", sa.Numeric(5, 2), nullable=False),
        sa.Column("production_score", sa.Numeric(7, 4), nullable=False),
        sa.Column("production_rank", sa.SmallInteger, nullable=False),
        sa.Column("annotator_a_label", sa.SmallInteger, nullable=False),
        sa.Column("annotator_b_label", sa.SmallInteger, nullable=False),
        sa.Column("relevance", sa.SmallInteger, nullable=False),
        sa.Column("label_source", sa.String(16), nullable=False),
        sa.Column("annotator_a_id", sa.String(16), nullable=False),
        sa.Column("annotator_b_id", sa.String(16), nullable=False),
        sa.Column("adjudicator_id", sa.String(16), nullable=True),
        sa.Column("adjudication_note", sa.Text, nullable=True),
        sa.Column("dataset_version", sa.String(32), nullable=False),
        sa.Column("is_simulated", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.UniqueConstraint("demand_pid", "candidate_pid", name="uq_match_eval_pair"),
        sa.UniqueConstraint("demand_pid", "production_rank", name="uq_match_eval_demand_rank"),
        sa.CheckConstraint(FEATURE_RANGE_SQL, name="ck_match_eval_features_range"),
        sa.CheckConstraint(
            "production_score >= 0 AND production_score <= 100",
            name="ck_match_eval_score_range",
        ),
        sa.CheckConstraint(
            "production_rank >= 1 AND production_rank <= 20",
            name="ck_match_eval_rank_range",
        ),
        sa.CheckConstraint(
            "annotator_a_label >= 0 AND annotator_a_label <= 3 "
            "AND annotator_b_label >= 0 AND annotator_b_label <= 3",
            name="ck_match_eval_annotator_labels",
        ),
        sa.CheckConstraint("relevance >= 0 AND relevance <= 3", name="ck_match_eval_relevance"),
        sa.CheckConstraint(
            "label_source IN ('consensus', 'adjudicated')",
            name="ck_match_eval_label_source",
        ),
        sa.CheckConstraint(
            "(label_source = 'consensus' AND annotator_a_label = annotator_b_label "
            "AND relevance = annotator_a_label "
            "AND adjudicator_id IS NULL AND adjudication_note IS NULL) OR "
            "(label_source = 'adjudicated' "
            "AND annotator_a_label <> annotator_b_label "
            "AND adjudicator_id IS NOT NULL AND adjudication_note IS NOT NULL "
            "AND length(btrim(adjudication_note)) > 0)",
            name="ck_match_eval_adjudication",
        ),
        sa.CheckConstraint("is_simulated = true", name="ck_match_eval_simulated"),
        schema="calib",
    )
    op.create_index("ix_match_eval_demand_pid", "match_eval", ["demand_pid"], schema="calib")
    op.create_index("ix_match_eval_relevance", "match_eval", ["relevance"], schema="calib")

    bind = op.get_bind()
    match_eval = sa.table(
        "match_eval",
        sa.column("org_id", UUID(as_uuid=True)),
        sa.column("site_id", UUID(as_uuid=True)),
        sa.column("created_by", UUID(as_uuid=True)),
        sa.column("demand_pid", sa.String),
        sa.column("candidate_pid", sa.String),
        sa.column("label_match_score", sa.Numeric(5, 2)),
        sa.column("track_similarity", sa.Numeric(5, 2)),
        sa.column("market_overlap", sa.Numeric(5, 2)),
        sa.column("cooperation_overlap", sa.Numeric(5, 2)),
        sa.column("semantic_similarity", sa.Numeric(5, 2)),
        sa.column("activity_score", sa.Numeric(5, 2)),
        sa.column("historical_success_rate", sa.Numeric(5, 2)),
        sa.column("learning_behavior_bonus", sa.Numeric(5, 2)),
        sa.column("event_participation_bonus", sa.Numeric(5, 2)),
        sa.column("production_score", sa.Numeric(7, 4)),
        sa.column("production_rank", sa.SmallInteger),
        sa.column("annotator_a_label", sa.SmallInteger),
        sa.column("annotator_b_label", sa.SmallInteger),
        sa.column("relevance", sa.SmallInteger),
        sa.column("label_source", sa.String),
        sa.column("annotator_a_id", sa.String),
        sa.column("annotator_b_id", sa.String),
        sa.column("adjudicator_id", sa.String),
        sa.column("adjudication_note", sa.Text),
        sa.column("dataset_version", sa.String),
        sa.column("is_simulated", sa.Boolean),
        schema="calib",
    )
    records = list(_records())
    op.bulk_insert(match_eval, records)
    _verify_seed(bind)

    op.execute(
        "COMMENT ON TABLE calib.match_eval IS "
        "'Fictional match calibration evaluation set; sim-calib-1; no real company or personal data'"
    )
    op.execute(
        "COMMENT ON COLUMN calib.match_eval.relevance IS "
        "'0=rejected/not interested, 1=member interest, 2=manager adopted, 3=matchmaking/deal'"
    )
    op.execute(
        "COMMENT ON COLUMN calib.match_eval.label_source IS "
        "'consensus=two independent labels agreed; adjudicated=documented feedback-evidence rule applied'"
    )
    op.execute(
        "COMMENT ON COLUMN calib.match_eval.is_simulated IS "
        "'always true: fictional data; labels come from independent annotation sessions'"
    )


def downgrade() -> None:
    op.drop_index("ix_match_eval_relevance", table_name="match_eval", schema="calib")
    op.drop_index("ix_match_eval_demand_pid", table_name="match_eval", schema="calib")
    op.drop_table("match_eval", schema="calib")
    # Keep the schema: it may be shared with other modules and is not owned by
    # this migration.  Dropping it here made downgrade fail with
    # DependentObjectsStillExist whenever another table lived in calib.
