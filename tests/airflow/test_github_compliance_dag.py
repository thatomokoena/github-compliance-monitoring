"""Dag structure and timetable tests for github_compliance."""

from __future__ import annotations

import importlib.util
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from github_compliance.orchestration import (
    CRON_EXPRESSION,
    CRON_TIMEZONE,
    DAG_ID,
    DATA_INTERVAL,
)
from shared.orchestration import DEFAULT_CATCHUP, DEFAULT_MAX_ACTIVE_RUNS

pytest.importorskip("airflow")

REPO_ROOT = Path(__file__).resolve().parents[2]
_DAG_CANDIDATES = (
    REPO_ROOT / "src" / "github_compliance" / "dags" / "github_compliance.py",
    Path("/opt/airflow/src/github_compliance/dags/github_compliance.py"),
)
DAG_FILE = next((path for path in _DAG_CANDIDATES if path.is_file()), _DAG_CANDIDATES[0])


def test_orchestration_constants() -> None:
    assert DAG_ID == "github_compliance"
    assert CRON_EXPRESSION == "0 0 * * *"
    assert CRON_TIMEZONE == "UTC"
    assert timedelta(days=1) == DATA_INTERVAL
    assert DEFAULT_CATCHUP is False
    assert DEFAULT_MAX_ACTIVE_RUNS == 1


def _load_dag_module() -> object:
    src = str(REPO_ROOT / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    spec = importlib.util.spec_from_file_location("github_compliance_dag", DAG_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_dag_timetable_and_task_order() -> None:
    from airflow.timetables.trigger import CronTriggerTimetable

    module = _load_dag_module()
    dag = module.github_compliance()  # type: ignore[attr-defined]

    assert dag.dag_id == DAG_ID
    assert dag.catchup is DEFAULT_CATCHUP
    assert dag.max_active_runs == DEFAULT_MAX_ACTIVE_RUNS

    timetable = dag.timetable
    assert isinstance(timetable, CronTriggerTimetable)
    serialized = timetable.serialize()
    assert serialized["expression"] == CRON_EXPRESSION
    assert "UTC" in str(serialized.get("timezone", CRON_TIMEZONE))
    interval = serialized.get("interval")
    if isinstance(interval, timedelta):
        assert interval == DATA_INTERVAL
    else:
        # Airflow serializes interval as total seconds (float).
        assert float(interval) == DATA_INTERVAL.total_seconds()

    assert set(dag.task_dict) == {"extract", "transform", "load"}
    assert dag.task_dict["extract"].downstream_task_ids == {"transform"}
    assert dag.task_dict["transform"].downstream_task_ids == {"load"}
