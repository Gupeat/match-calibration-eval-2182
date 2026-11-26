"""Migration upgrade, downgrade and upgrade again on a disposable PG16."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

from scripts.pg_runtime import run_migrations, temporary_postgres

REPO_ROOT = Path(__file__).resolve().parents[1]


def _alembic(url: str, *args: str) -> None:
    env = dict(os.environ)
    env["DATABASE_URL"] = url
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_upgrade_downgrade_upgrade():
    with temporary_postgres() as url:
        run_migrations(url)
        engine = create_engine(url)
        with engine.begin() as conn:
            assert conn.execute(text("SELECT count(*) FROM calib.match_eval")).scalar_one() == 4000
            # A shared calib schema owned by another module must survive our downgrade.
            conn.execute(text("CREATE TABLE calib.other_module (id integer PRIMARY KEY)"))
            conn.execute(text("INSERT INTO calib.other_module VALUES (1)"))
        _alembic(url, "downgrade", "base")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT to_regclass('calib.match_eval')")).scalar_one() is None
            assert conn.execute(text("SELECT count(*) FROM calib.other_module")).scalar_one() == 1
        _alembic(url, "upgrade", "head")
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM calib.match_eval")).scalar_one() == 4000
            assert conn.execute(text("SELECT count(*) FROM calib.other_module")).scalar_one() == 1
        engine.dispose()


def test_consensus_constraint_rejects_mismatched_relevance():
    with temporary_postgres() as url:
        run_migrations(url)
        engine = create_engine(url)
        with engine.begin() as conn:
            demand, candidate = conn.execute(
                text(
                    "SELECT demand_pid, candidate_pid FROM calib.match_eval "
                    "WHERE label_source = 'consensus' LIMIT 1"
                )
            ).one()
            try:
                conn.execute(
                    text(
                        "UPDATE calib.match_eval SET relevance = (annotator_a_label + 1) % 4 "
                        "WHERE demand_pid = :demand AND candidate_pid = :candidate"
                    ),
                    {"demand": demand, "candidate": candidate},
                )
            except Exception as exc:
                assert "ck_match_eval_adjudication" in str(exc)
            else:
                raise AssertionError("consensus row with mismatched relevance was accepted")
        engine.dispose()


def test_adjudicated_constraint_requires_disagreement():
    with temporary_postgres() as url:
        run_migrations(url)
        engine = create_engine(url)
        with engine.begin() as conn:
            demand, candidate = conn.execute(
                text(
                    "SELECT demand_pid, candidate_pid FROM calib.match_eval "
                    "WHERE label_source = 'adjudicated' LIMIT 1"
                )
            ).one()
            conn.execute(
                text(
                    "UPDATE calib.match_eval SET adjudication_note = 'third-party review reason' "
                    "WHERE demand_pid = :demand AND candidate_pid = :candidate"
                ),
                {"demand": demand, "candidate": candidate},
            )
            row = conn.execute(
                text(
                    "SELECT annotator_a_label, annotator_b_label, adjudication_note "
                    "FROM calib.match_eval WHERE demand_pid = :demand AND candidate_pid = :candidate"
                ),
                {"demand": demand, "candidate": candidate},
            ).one()
            assert row.annotator_a_label != row.annotator_b_label
            assert row.adjudication_note == "third-party review reason"

            demand, candidate = conn.execute(
                text(
                    "SELECT demand_pid, candidate_pid FROM calib.match_eval "
                    "WHERE label_source = 'consensus' LIMIT 1"
                )
            ).one()
            try:
                conn.execute(
                    text(
                        "UPDATE calib.match_eval SET label_source = 'adjudicated', "
                        "adjudicator_id = 'ADJ-01', adjudication_note = 'invalid override' "
                        "WHERE demand_pid = :demand AND candidate_pid = :candidate"
                    ),
                    {"demand": demand, "candidate": candidate},
                )
            except Exception as exc:
                assert "ck_match_eval_adjudication" in str(exc)
            else:
                raise AssertionError("adjudicated row with agreeing labels was accepted")
        engine.dispose()
