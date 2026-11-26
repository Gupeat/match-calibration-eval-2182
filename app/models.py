"""SQLAlchemy model for the calibration evaluation set."""
from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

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

FEATURE_RANGE_SQL = " AND ".join(
    f"{column} >= 0 AND {column} <= 100" for column in FEATURE_COLUMNS
)

LABEL_SOURCE_SQL = (
    "(label_source = 'consensus' AND annotator_a_label = annotator_b_label "
    "AND relevance = annotator_a_label "
    "AND adjudicator_id IS NULL AND adjudication_note IS NULL) OR "
    "(label_source = 'adjudicated' "
    "AND annotator_a_label <> annotator_b_label "
    "AND adjudicator_id IS NOT NULL AND adjudication_note IS NOT NULL "
    "AND length(btrim(adjudication_note)) > 0)"
)


class Base(DeclarativeBase):
    pass


class MatchEval(Base):
    __tablename__ = "match_eval"
    __table_args__ = (
        UniqueConstraint("demand_pid", "candidate_pid", name="uq_match_eval_pair"),
        UniqueConstraint("demand_pid", "production_rank", name="uq_match_eval_demand_rank"),
        CheckConstraint(FEATURE_RANGE_SQL, name="ck_match_eval_features_range"),
        CheckConstraint("production_score >= 0 AND production_score <= 100", name="ck_match_eval_score_range"),
        CheckConstraint("production_rank >= 1 AND production_rank <= 20", name="ck_match_eval_rank_range"),
        CheckConstraint(
            "annotator_a_label >= 0 AND annotator_a_label <= 3 "
            "AND annotator_b_label >= 0 AND annotator_b_label <= 3",
            name="ck_match_eval_annotator_labels",
        ),
        CheckConstraint("relevance >= 0 AND relevance <= 3", name="ck_match_eval_relevance"),
        CheckConstraint("label_source IN ('consensus', 'adjudicated')", name="ck_match_eval_label_source"),
        CheckConstraint(LABEL_SOURCE_SQL, name="ck_match_eval_adjudication"),
        CheckConstraint("is_simulated = true", name="ck_match_eval_simulated"),
        Index("ix_match_eval_demand_pid", "demand_pid"),
        Index("ix_match_eval_relevance", "relevance"),
        {"schema": "calib"},
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    org_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    demand_pid: Mapped[str] = mapped_column(String(16), nullable=False)
    candidate_pid: Mapped[str] = mapped_column(String(16), nullable=False)

    label_match_score: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)
    track_similarity: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)
    market_overlap: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)
    cooperation_overlap: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)
    semantic_similarity: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)
    activity_score: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)
    historical_success_rate: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)
    learning_behavior_bonus: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)
    event_participation_bonus: Mapped[object] = mapped_column(Numeric(5, 2), nullable=False)

    production_score: Mapped[object] = mapped_column(Numeric(7, 4), nullable=False)
    production_rank: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    annotator_a_label: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    annotator_b_label: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    relevance: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    label_source: Mapped[str] = mapped_column(String(16), nullable=False)
    annotator_a_id: Mapped[str] = mapped_column(String(16), nullable=False)
    annotator_b_id: Mapped[str] = mapped_column(String(16), nullable=False)
    adjudicator_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    adjudication_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    dataset_version: Mapped[str] = mapped_column(String(32), nullable=False)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
