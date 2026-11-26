#!/usr/bin/env python3
"""Candidate acceptance runner for #2182.

The first artifact written is a FAIL record.  The runner then starts a real
temporary PostgreSQL 16, applies the Alembic migration, runs the test suite,
recomputes kappa and score/rank from raw data, checks the annotation spec,
scans for synthetic PII and proves the validator rejects corrupted data.
Only when every gate passes does artifacts/acceptance.json become PASS.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, text

from scripts.pg_runtime import temporary_postgres

REPO_ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = REPO_ROOT / "artifacts"
PYTHON = sys.executable

STARTED = ARTIFACTS / "acceptance-started.json"
ACCEPTANCE_JSON = ARTIFACTS / "acceptance.json"
PROGRESS = ARTIFACTS / "acceptance-progress.jsonl"
ENVIRONMENT = ARTIFACTS / "environment.json"
MIGRATION = ARTIFACTS / "migration.json"
REPRO = ARTIFACTS / "repro-check.json"
PYTEST_TXT = ARTIFACTS / "pytest.txt"
STEPS_JSON = ARTIFACTS / "steps.json"
MANIFEST = ARTIFACTS / "evidence-manifest.json"
ACCEPTANCE_MD = ARTIFACTS / "ACCEPTANCE.md"
KAPPA_JSON = ARTIFACTS / "annotation-metrics.json"
VALIDATION_JSON = ARTIFACTS / "validation.json"
SPEC_JSON = ARTIFACTS / "spec-check.json"
PII_JSON = ARTIFACTS / "pii-scan.json"
NEGATIVE_JSON = ARTIFACTS / "negative-probe.json"
FEEDBACK_JSON = ARTIFACTS / "feedback-check.json"

STALE_ARTIFACTS = [
    KAPPA_JSON,
    VALIDATION_JSON,
    SPEC_JSON,
    PII_JSON,
    NEGATIVE_JSON,
    FEEDBACK_JSON,
    MIGRATION,
    ENVIRONMENT,
    REPRO,
    PYTEST_TXT,
    STEPS_JSON,
    MANIFEST,
    ACCEPTANCE_MD,
]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sanitize_text(value: str, db_url: str | None = None) -> str:
    text_value = str(value)
    if db_url:
        text_value = text_value.replace(db_url, "<database-url>")
    replacements = [
        (PYTHON, "python"),
        (str(REPO_ROOT), "<repo>"),
        (str(REPO_ROOT).replace("\\", "/"), "<repo>"),
        (str(Path.home()), "<home>"),
        (str(Path.home()).replace("\\", "/"), "<home>"),
        (str(Path(tempfile.gettempdir())), "<tmp>"),
        (str(Path(tempfile.gettempdir())).replace("\\", "/"), "<tmp>"),
    ]
    for needle, label in replacements:
        if needle:
            text_value = text_value.replace(needle, label)
    return text_value


def truncate(value: str, limit: int = 20000) -> str:
    if len(value) <= limit:
        return value
    return value[:limit] + "\n...[truncated by acceptance runner]"


def append_progress(event: str, payload: dict[str, Any]) -> None:
    line = {"at": now(), "event": event, **payload}
    with PROGRESS.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")


def package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def collect_environment() -> dict[str, Any]:
    return {
        "captured_at": now(),
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "packages": {
            name: package_version(name)
            for name in ("SQLAlchemy", "alembic", "psycopg2-binary", "pgserver", "pytest")
        },
    }


def run_step(
    name: str,
    argv: list[str],
    display: str,
    *,
    env_extra: dict[str, str] | None = None,
    timeout: int = 600,
    db_url: str | None = None,
) -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if env_extra:
        env.update(env_extra)
    started = time.perf_counter()
    stdout = ""
    stderr = ""
    exit_code: int | None = None
    try:
        proc = subprocess.run(
            argv,
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        exit_code = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        exit_code = 124
        stdout = exc.stdout if isinstance(exc.stdout, str) else ""
        stderr = (exc.stderr if isinstance(exc.stderr, str) else "") + "\n[timeout]"
    except Exception as exc:  # noqa: BLE001 - recorded as acceptance evidence
        exit_code = 125
        stderr = f"{type(exc).__name__}: {exc}"
    duration = round(time.perf_counter() - started, 3)
    step = {
        "name": name,
        "display": display,
        "exit_code": exit_code,
        "duration_seconds": duration,
        "result": "PASS" if exit_code == 0 else "FAIL",
        "stdout": truncate(sanitize_text(stdout, db_url)),
        "stderr": truncate(sanitize_text(stderr, db_url)),
    }
    append_progress(
        "step_finished",
        {"name": name, "exit_code": exit_code, "result": step["result"], "duration_seconds": duration},
    )
    return step


def collect_db_metrics(url: str) -> dict[str, Any]:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            server_version = conn.execute(text("SHOW server_version")).scalar_one()
            revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            rows = conn.execute(text("SELECT count(*) FROM calib.match_eval WHERE deleted_at IS NULL")).scalar_one()
            demands = conn.execute(
                text("SELECT count(DISTINCT demand_pid) FROM calib.match_eval WHERE deleted_at IS NULL")
            ).scalar_one()
            pairs = conn.execute(
                text(
                    "SELECT count(*) AS n FROM calib.match_eval WHERE deleted_at IS NULL "
                    "GROUP BY demand_pid ORDER BY n"
                )
            ).scalars().all()
            columns = conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema = 'calib' AND table_name = 'match_eval'"
                )
            ).scalar_one()
            feature_columns = conn.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema = 'calib' AND table_name = 'match_eval' "
                    "AND column_name = ANY(ARRAY["
                    "'label_match_score','track_similarity','market_overlap','cooperation_overlap',"
                    "'semantic_similarity','activity_score','historical_success_rate',"
                    "'learning_behavior_bonus','event_participation_bonus'])"
                )
            ).scalar_one()
            label_sources = {
                str(source): count
                for source, count in conn.execute(
                    text(
                        "SELECT label_source, count(*) FROM calib.match_eval "
                        "WHERE deleted_at IS NULL GROUP BY label_source ORDER BY label_source"
                    )
                ).all()
            }
            relevance = {
                str(level): count
                for level, count in conn.execute(
                    text(
                        "SELECT relevance, count(*) FROM calib.match_eval "
                        "WHERE deleted_at IS NULL GROUP BY relevance ORDER BY relevance"
                    )
                ).all()
            }
            score_min, score_max = conn.execute(
                text(
                    "SELECT min(production_score), max(production_score) FROM calib.match_eval "
                    "WHERE deleted_at IS NULL"
                )
            ).one()
            constraints = conn.execute(
                text("SELECT count(*) FROM pg_constraint WHERE conrelid = 'calib.match_eval'::regclass")
            ).scalar_one()
        return {
            "server_version": str(server_version),
            "revision": str(revision),
            "rows": int(rows),
            "demands": int(demands),
            "pairs_per_demand": {int(n): len(pairs) for n in sorted(set(pairs))},
            "columns": int(columns),
            "feature_columns": int(feature_columns),
            "constraints": int(constraints),
            "label_sources": label_sources,
            "relevance": relevance,
            "score_min": str(score_min),
            "score_max": str(score_max),
        }
    finally:
        engine.dispose()


def load_artifact(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = read_json(path)
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def evidence_entry(relative: str) -> dict[str, Any] | None:
    path = REPO_ROOT / relative
    if not path.exists() or not path.is_file():
        return None
    stat = path.stat()
    return {
        "path": relative,
        "sha256": sha256_file(path),
        "bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
    }


def evidence_paths() -> list[str]:
    return [
        "data/match_eval_4000.csv",
        "data/feedback-events.csv",
        "data/feedback-summary.json",
        "docs/ANNOTATION-SPEC.md",
        "README.md",
        "alembic.ini",
        "alembic/env.py",
        "alembic/versions/0001_match_eval.py",
        "app/calibration.py",
        "app/config.py",
        "app/models.py",
        "app/s3_match.py",
        "scripts/generate_eval_set.py",
        "scripts/compute_kappa.py",
        "scripts/metrics.py",
        "scripts/validate_eval.py",
        "scripts/check_feedback.py",
        "scripts/check_spec.py",
        "scripts/scan_pii.py",
        "scripts/negative_probe.py",
        "scripts/pg_runtime.py",
        "scripts/run_acceptance.py",
        "pyproject.toml",
        "artifacts/acceptance-started.json",
        "artifacts/acceptance.json",
        "artifacts/acceptance-progress.jsonl",
        "artifacts/environment.json",
        "artifacts/migration.json",
        "artifacts/repro-check.json",
        "artifacts/pytest.txt",
        "artifacts/annotation-metrics.json",
        "artifacts/validation.json",
        "artifacts/spec-check.json",
        "artifacts/pii-scan.json",
        "artifacts/negative-probe.json",
        "artifacts/feedback-check.json",
        "artifacts/steps.json",
        "artifacts/ACCEPTANCE.md",
    ]


def build_manifest(status: str) -> dict[str, Any]:
    entries = []
    missing = []
    for relative in evidence_paths():
        entry = evidence_entry(relative)
        if entry is None:
            missing.append(relative)
        else:
            entries.append(entry)
    return {
        "status": status,
        "generated_at": now(),
        "algorithm": "sha256",
        "root": "repo",
        "count": len(entries),
        "total_bytes": sum(entry["bytes"] for entry in entries),
        "missing": missing,
        "files": entries,
    }


def acceptance_markdown(
    status: str,
    started_at: str,
    finished_at: str,
    started_sha256: str,
    steps: list[dict[str, Any]],
    failures: list[str],
    db_metrics: dict[str, Any],
    kappa: dict[str, Any] | None,
    validation: dict[str, Any] | None,
    spec: dict[str, Any] | None,
    pii: dict[str, Any] | None,
    negative: dict[str, Any] | None,
    feedback: dict[str, Any] | None,
) -> str:
    lines: list[str] = []
    lines.append("# Acceptance Report")
    lines.append("")
    lines.append(f"- Final status: **{status}**")
    lines.append(f"- Started: {started_at}")
    lines.append(f"- Finished: {finished_at}")
    lines.append(
        "- Started record: artifacts/acceptance-started.json "
        f"(sha256 {started_sha256})"
    )
    lines.append("- Dataset and annotations are synthetic; this is not human annotation.")
    lines.append("")
    lines.append("## Environment")
    lines.append("")
    lines.append(f"- Python: {platform.python_version()}")
    if db_metrics:
        lines.append(f"- PostgreSQL server_version: {db_metrics.get('server_version')}")
        lines.append(f"- Alembic revision: {db_metrics.get('revision')}")
    lines.append("")
    lines.append("## Checks")
    lines.append("")
    lines.append("| Check | Exit code | Result | Seconds |")
    lines.append("|---|---:|---|---:|")
    for step in steps:
        lines.append(
            f"| {step.get('name')} | {step.get('exit_code')} | {step.get('result')} | "
            f"{step.get('duration_seconds')} |"
        )
    lines.append("")
    lines.append("## Dataset and annotation")
    lines.append("")
    if db_metrics:
        lines.append(f"- Rows: {db_metrics.get('rows')}")
        lines.append(f"- Demand cards: {db_metrics.get('demands')}")
        lines.append(f"- Pairs per demand: {db_metrics.get('pairs_per_demand')}")
        lines.append(f"- Feature columns: {db_metrics.get('feature_columns')} / 9")
        lines.append(f"- Label sources: {db_metrics.get('label_sources')}")
        lines.append(f"- Relevance distribution: {db_metrics.get('relevance')}")
    if kappa:
        lines.append(
            f"- Cohen's kappa (raw two label columns): {kappa.get('kappa')} "
            f"(threshold {kappa.get('threshold')}, passed={kappa.get('passed')})"
        )
    if validation:
        metrics = validation.get("metrics", {})
        if isinstance(metrics, dict):
            lines.append(
                f"- Disagreements adjudicated: {metrics.get('adjudicated')} / "
                f"{metrics.get('disagreements')}"
            )
    if spec:
        lines.append(
            f"- Annotation spec examples: {spec.get('positive')} positive + "
            f"{spec.get('negative')} negative; per level {spec.get('per_level')}"
        )
    if pii:
        lines.append(f"- PII scan: {pii.get('status')} with {pii.get('findings_count')} findings")
    if negative:
        lines.append(
            f"- Negative probes: {negative.get('status')} with "
            f"{len(negative.get('cases', []))} validator-rejection cases"
        )
    if feedback:
        lines.append(
            f"- Feedback truth: {feedback.get('status')}; included rows "
            f"{feedback.get('rows')}, no-feedback excluded {feedback.get('no_feedback_excluded')}"
        )
    lines.append("")
    if failures:
        lines.append("## Failures")
        lines.append("")
        for failure in failures:
            lines.append(f"- {failure}")
        lines.append("")
    lines.append("## Evidence")
    lines.append("")
    lines.append(
        "Every evidence file is listed with sha256, size and modification time in "
        "artifacts/evidence-manifest.json."
    )
    lines.append("")
    lines.append("## Reproduce")
    lines.append("")
    lines.append("~~~sh")
    lines.append("python -m pip install -e .[test]")
    lines.append("python scripts/run_acceptance.py")
    lines.append("~~~")
    lines.append("")
    lines.append("The runner starts a temporary PostgreSQL 16 and removes it afterwards; it never publishes.")
    return "\n".join(lines) + "\n"


def rebuild_root_manifest() -> int:
    """Rewrite MANIFEST.sha256 after the final artifacts are in place.

    The candidate package copies this file, so stale artifact hashes would make
    the delivered manifest contradict the delivered files.
    """
    skip_dirs = {".git", ".pytest_cache", "__pycache__", "node_modules"}
    entries: list[str] = []
    for path in sorted(REPO_ROOT.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(REPO_ROOT)
        if relative.name == "MANIFEST.sha256":
            continue
        if any(part in skip_dirs for part in relative.parts):
            continue
        entries.append(f"{sha256_file(path)}  {relative.as_posix()}")
    (REPO_ROOT / "MANIFEST.sha256").write_text("\n".join(entries) + "\n", encoding="utf-8", newline="\n")
    return len(entries)


def main() -> int:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    for stale in STALE_ARTIFACTS:
        try:
            stale.unlink()
        except FileNotFoundError:
            pass
    PROGRESS.write_text("", encoding="utf-8")

    started_at = now()
    started_payload = {
        "status": "STARTED",
        "phase": "started",
        "started_at": started_at,
        "reason": "acceptance runner started; this record is written before any check",
        "note": "The final PASS/FAIL is artifacts/acceptance.json; this is not a failure record.",
    }
    write_json(STARTED, started_payload)
    started_sha256 = sha256_file(STARTED)
    write_json(
        ACCEPTANCE_JSON,
        {
            "status": "FAIL",
            "phase": "started",
            "started_at": started_at,
            "started_artifact": "artifacts/acceptance-started.json",
            "started_sha256": started_sha256,
            "steps": [],
            "failures": ["acceptance runner has not completed"],
        },
    )
    append_progress("started", {"status": "STARTED", "artifact": "artifacts/acceptance-started.json"})

    steps: list[dict[str, Any]] = []
    failures: list[str] = []
    db_metrics: dict[str, Any] = {}
    db_ready = False
    db_url: str | None = None
    pytest_passed: int | None = None
    pg_context = None

    environment = collect_environment()
    write_json(ENVIRONMENT, environment)
    steps.append(
        {
            "name": "environment",
            "display": "read local runtime versions",
            "exit_code": 0,
            "duration_seconds": 0.0,
            "result": "PASS",
            "stdout": "",
            "stderr": "",
        }
    )
    append_progress("environment", {"python": environment["python_version"]})

    try:
        pg_context = temporary_postgres()
        db_url = pg_context.__enter__()
        append_progress("postgres_started", {"server": "temporary PostgreSQL 16"})
        migration_step = run_step(
            "migration_upgrade",
            [PYTHON, "-m", "alembic", "upgrade", "head"],
            "python -m alembic upgrade head",
            env_extra={"DATABASE_URL": db_url},
            db_url=db_url,
            timeout=240,
        )
        steps.append(migration_step)
        if migration_step["exit_code"] != 0:
            failures.append("Alembic migration failed")
        else:
            db_ready = True
            try:
                db_metrics = collect_db_metrics(db_url)
            except Exception as exc:  # noqa: BLE001 - recorded as acceptance evidence
                failures.append(f"database metrics query failed: {type(exc).__name__}: {exc}")
            write_json(
                MIGRATION,
                {
                    "status": "PASS" if migration_step["exit_code"] == 0 and db_metrics else "FAIL",
                    "command": "python -m alembic upgrade head",
                    **db_metrics,
                    "exit_code": migration_step["exit_code"],
                    "duration_seconds": migration_step["duration_seconds"],
                    "captured_at": now(),
                },
            )
            append_progress(
                "migration_checked",
                {"rows": db_metrics.get("rows"), "demands": db_metrics.get("demands")},
            )

        generator_step = run_step(
            "generator_repro",
            [PYTHON, "scripts/generate_eval_set.py", "--check"],
            "python scripts/generate_eval_set.py --check",
            timeout=120,
        )
        steps.append(generator_step)
        if generator_step["exit_code"] != 0:
            failures.append("byte-for-byte generator check failed")
        repro_payload: dict[str, Any] = {
            "status": "PASS" if generator_step["exit_code"] == 0 else "FAIL",
            "csv_sha256": sha256_file(REPO_ROOT / "data" / "match_eval_4000.csv"),
            "captured_at": now(),
        }
        try:
            parsed = json.loads(generator_step["stdout"])
            if isinstance(parsed, dict):
                repro_payload.update(parsed)
        except Exception:
            repro_payload["raw_stdout"] = generator_step["stdout"]
        write_json(REPRO, repro_payload)

        feedback_step = run_step(
            "feedback_consistency",
            [PYTHON, "scripts/check_feedback.py", "--json", str(FEEDBACK_JSON)],
            "python scripts/check_feedback.py --json artifacts/feedback-check.json",
            timeout=120,
        )
        steps.append(feedback_step)
        if feedback_step["exit_code"] != 0:
            failures.append("feedback truth check failed")

        pytest_env = {"PYTHONPATH": str(REPO_ROOT)}
        pytest_display = "python -m pytest -q -o addopts="
        if db_ready and db_url:
            pytest_env["TEST_DATABASE_URL"] = db_url
            pytest_display = "TEST_DATABASE_URL=<database-url> python -m pytest -q"
        pytest_step = run_step(
            "pytest",
            [PYTHON, "-m", "pytest", "-q", "-o", "addopts="],
            pytest_display,
            env_extra=pytest_env,
            db_url=db_url,
            timeout=600,
        )
        steps.append(pytest_step)
        PYTEST_TXT.write_text(
            sanitize_text(pytest_step["stdout"] + "\n" + pytest_step["stderr"], db_url),
            encoding="utf-8",
        )
        pytest_match = re.search(r"(\d+) passed", pytest_step["stdout"])
        pytest_passed = int(pytest_match.group(1)) if pytest_match else None
        if pytest_step["exit_code"] != 0:
            failures.append("pytest suite failed")
        if pytest_passed is None:
            failures.append("pytest output did not report a passed test count")

        if db_ready and db_url:
            db_steps = [
                (
                    "kappa_recompute",
                    [
                        PYTHON,
                        "scripts/compute_kappa.py",
                        "--database-url",
                        db_url,
                        "--json",
                        str(KAPPA_JSON),
                    ],
                    "python scripts/compute_kappa.py --database-url <database-url> --json artifacts/annotation-metrics.json",
                ),
                (
                    "validator",
                    [
                        PYTHON,
                        "scripts/validate_eval.py",
                        "--database-url",
                        db_url,
                        "--json",
                        str(VALIDATION_JSON),
                    ],
                    "python scripts/validate_eval.py --database-url <database-url> --json artifacts/validation.json",
                ),
                (
                    "negative_probes",
                    [
                        PYTHON,
                        "scripts/negative_probe.py",
                        "--database-url",
                        db_url,
                        "--json",
                        str(NEGATIVE_JSON),
                    ],
                    "python scripts/negative_probe.py --database-url <database-url> --json artifacts/negative-probe.json",
                ),
            ]
            for name, argv, display in db_steps:
                step = run_step(name, argv, display, db_url=db_url, timeout=300)
                steps.append(step)
                if step["exit_code"] != 0:
                    failures.append(f"{name} failed")
        else:
            for name, display in (
                ("kappa_recompute", "python scripts/compute_kappa.py --database-url <database-url>"),
                ("validator", "python scripts/validate_eval.py --database-url <database-url>"),
                ("negative_probes", "python scripts/negative_probe.py --database-url <database-url>"),
            ):
                steps.append(
                    {
                        "name": name,
                        "display": display,
                        "exit_code": None,
                        "duration_seconds": 0.0,
                        "result": "SKIP",
                        "stdout": "",
                        "stderr": "database unavailable",
                    }
                )
                failures.append(f"{name} skipped because the database was unavailable")

        spec_step = run_step(
            "annotation_spec",
            [PYTHON, "scripts/check_spec.py", "--json", str(SPEC_JSON)],
            "python scripts/check_spec.py --json artifacts/spec-check.json",
            timeout=120,
        )
        steps.append(spec_step)
        if spec_step["exit_code"] != 0:
            failures.append("annotation spec check failed")

        pii_step = run_step(
            "pii_scan",
            [PYTHON, "scripts/scan_pii.py", "--json", str(PII_JSON)],
            "python scripts/scan_pii.py --json artifacts/pii-scan.json",
            timeout=120,
        )
        steps.append(pii_step)
        if pii_step["exit_code"] != 0:
            failures.append("PII scan failed")

    except Exception as exc:  # noqa: BLE001 - recorded as acceptance evidence
        failures.append(f"unhandled acceptance error: {type(exc).__name__}: {exc}")
    finally:
        if pg_context is not None:
            try:
                pg_context.__exit__(None, None, None)
            except Exception:
                pass

    kappa = load_artifact(KAPPA_JSON)
    validation = load_artifact(VALIDATION_JSON)
    spec = load_artifact(SPEC_JSON)
    pii = load_artifact(PII_JSON)
    negative = load_artifact(NEGATIVE_JSON)
    feedback = load_artifact(FEEDBACK_JSON)

    if kappa is None:
        failures.append("annotation-metrics.json missing")
    elif kappa.get("passed") is not True or kappa.get("kappa") is None:
        failures.append("kappa result did not pass")
    elif float(kappa["kappa"]) < 0.60:
        failures.append("kappa below 0.60")

    if validation is None:
        failures.append("validation.json missing")
    elif validation.get("status") != "PASS":
        failures.append("independent validator did not pass")

    if spec is None:
        failures.append("spec-check.json missing")
    elif spec.get("status") != "PASS" or spec.get("positive") != 12 or spec.get("negative") != 12:
        failures.append("annotation spec counts did not pass")

    if pii is None:
        failures.append("pii-scan.json missing")
    elif pii.get("status") != "PASS" or pii.get("findings_count") != 0:
        failures.append("PII scan did not pass")

    if negative is None:
        failures.append("negative-probe.json missing")
    elif negative.get("status") != "PASS":
        failures.append("negative probes did not pass")
    elif not all(case.get("passed") for case in negative.get("cases", [])):
        failures.append("at least one negative probe did not demonstrate a validator failure")

    if feedback is None:
        failures.append("feedback-check.json missing")
    elif feedback.get("status") != "PASS":
        failures.append("feedback truth check did not pass")
    elif not feedback.get("no_feedback_excluded"):
        failures.append("no-feedback exclusion was not exercised")

    if any(step.get("result") != "PASS" for step in steps):
        failures.append("one or more acceptance steps did not pass")

    if any("\ufffd" in json.dumps(step, ensure_ascii=False) for step in steps):
        failures.append("acceptance step text contains U+FFFD replacement characters")

    status = "PASS" if not failures and db_ready and db_metrics else "FAIL"
    finished_at = now()

    result_metrics = {
        "rows": db_metrics.get("rows"),
        "demands": db_metrics.get("demands"),
        "pairs_per_demand": db_metrics.get("pairs_per_demand"),
        "feature_columns": db_metrics.get("feature_columns"),
        "server_version": db_metrics.get("server_version"),
        "revision": db_metrics.get("revision"),
        "kappa": kappa.get("kappa") if kappa else None,
        "disagreements": (validation or {}).get("metrics", {}).get("disagreements"),
        "adjudicated": (validation or {}).get("metrics", {}).get("adjudicated"),
        "consensus": (validation or {}).get("metrics", {}).get("consensus"),
        "consensus_overridden": (validation or {}).get("metrics", {}).get("consensus_overridden"),
        "spec_positive": spec.get("positive") if spec else None,
        "spec_negative": spec.get("negative") if spec else None,
        "pii_findings": pii.get("findings_count") if pii else None,
        "negative_cases": len(negative.get("cases", [])) if negative else None,
        "feedback_excluded": feedback.get("no_feedback_excluded") if feedback else None,
        "pytest_passed": pytest_passed,
    }

    outputs_written_last = {
        "artifacts/acceptance.json",
        "artifacts/steps.json",
        "artifacts/ACCEPTANCE.md",
    }
    missing_before_final = [
        relative
        for relative in evidence_paths()
        if relative not in outputs_written_last and evidence_entry(relative) is None
    ]
    if missing_before_final:
        failures.append(f"evidence missing before final acceptance: {missing_before_final}")
        status = "FAIL"

    write_json(
        STEPS_JSON,
        {
            "status": status,
            "started_at": started_at,
            "finished_at": finished_at,
            "steps": steps,
            "failures": failures,
        },
    )
    ACCEPTANCE_MD.write_text(
        acceptance_markdown(
            status,
            started_at,
            finished_at,
            started_sha256,
            steps,
            failures,
            db_metrics,
            kappa,
            validation,
            spec,
            pii,
            negative,
            feedback,
        ),
        encoding="utf-8",
    )
    append_progress("finished", {"status": status, "failures": failures})

    final_payload = {
        "status": status,
        "all_passed": status == "PASS",
        "tests_passed": pytest_passed,
        "started_at": started_at,
        "finished_at": finished_at,
        "started_artifact": "artifacts/acceptance-started.json",
        "started_sha256": started_sha256,
        "db_ready": db_ready,
        "steps": [
            {key: value for key, value in step.items() if key not in ("stdout", "stderr")}
            for step in steps
        ],
        "failures": failures,
        "metrics": result_metrics,
        "evidence_manifest": "artifacts/evidence-manifest.json",
        "acceptance_report": "artifacts/ACCEPTANCE.md",
        "dataset_note": "All demand cards, candidates and features are synthetic; labels come from independent AI annotation sessions, not human annotators.",
    }
    # Ordering is part of the evidence contract: the final PASS/FAIL must exist
    # before the manifest that hashes it, and the manifest before the root hash
    # list.  The audit can therefore prove the manifest is not a pre-written
    # placeholder.
    write_json(ACCEPTANCE_JSON, final_payload)
    time.sleep(0.05)
    manifest = build_manifest(status)
    write_json(MANIFEST, manifest)
    time.sleep(0.05)
    root_manifest_count = rebuild_root_manifest()
    assert (
        STARTED.stat().st_mtime
        <= ACCEPTANCE_JSON.stat().st_mtime
        <= MANIFEST.stat().st_mtime
        <= (REPO_ROOT / "MANIFEST.sha256").stat().st_mtime
    ), "acceptance evidence was written out of order"
    print(
        json.dumps(
            {
                "status": status,
                "failures": failures,
                "metrics": result_metrics,
                "manifest_files": manifest["count"],
                "root_manifest_files": root_manifest_count,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
