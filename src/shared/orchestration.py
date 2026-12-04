"""Cross-pipeline Airflow Dag defaults and timetable helpers."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from shared.alerting import on_task_failure

DEFAULT_CATCHUP = False
DEFAULT_MAX_ACTIVE_RUNS = 1
DEFAULT_DATA_INTERVAL = timedelta(days=1)


def default_dag_args() -> dict[str, Any]:
    """Return shared ``default_args`` for every pipeline Dag."""
    return {
        "on_failure_callback": on_task_failure,
    }


def daily_cron_timetable(
    cron_expression: str,
    *,
    timezone: str,
    interval: timedelta = DEFAULT_DATA_INTERVAL,
) -> Any:
    """Build a ``CronTriggerTimetable`` with an explicit data interval.

    Import of ``CronTriggerTimetable`` is deferred so unit tests that only need
    constants do not require Airflow to be installed.
    """
    from airflow.timetables.trigger import CronTriggerTimetable

    return CronTriggerTimetable(
        cron_expression,
        timezone=timezone,
        interval=interval,
    )
