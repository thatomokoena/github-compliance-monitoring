"""Airflow 3.3.0 Dag: github_compliance (extract >> transform >> load)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from airflow.sdk import dag, get_current_context, task

from github_compliance.bronze.extract import run_extract_from_context
from github_compliance.gold.load import run_load_from_transform_meta
from github_compliance.orchestration import (
    CRON_EXPRESSION,
    CRON_TIMEZONE,
    DAG_ID,
    DAG_TAGS,
    DATA_INTERVAL,
)
from github_compliance.silver.transform import run_transform_from_extract_meta
from shared.orchestration import (
    DEFAULT_CATCHUP,
    DEFAULT_MAX_ACTIVE_RUNS,
    daily_cron_timetable,
    default_dag_args,
)

TIMETABLE = daily_cron_timetable(
    CRON_EXPRESSION,
    timezone=CRON_TIMEZONE,
    interval=DATA_INTERVAL,
)


@dag(
    dag_id=DAG_ID,
    schedule=TIMETABLE,
    start_date=datetime(2026, 1, 1, tzinfo=UTC),
    catchup=DEFAULT_CATCHUP,
    max_active_runs=DEFAULT_MAX_ACTIVE_RUNS,
    default_args=default_dag_args(),
    tags=list(DAG_TAGS),
)
def github_compliance() -> None:
    """Daily compliance pipeline for the home-assistant GitHub organisation."""

    @task
    def extract() -> dict[str, Any]:
        """Extract GitHub PR datasets into bronze NDJSON on MinIO."""
        context = get_current_context()
        return run_extract_from_context(dict(context))

    @task
    def transform(extract_meta: dict[str, Any]) -> dict[str, Any]:
        """Validate bronze, write silver Delta, and score merged PR compliance."""
        return run_transform_from_extract_meta(extract_meta)

    @task
    def load(transform_meta: dict[str, Any]) -> dict[str, Any]:
        """Upsert silver pr_compliance into gold Postgres."""
        return run_load_from_transform_meta(transform_meta)

    load(transform(extract()))


github_compliance()
