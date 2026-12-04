"""Bronze/silver object-key helpers."""

from __future__ import annotations

import re
from datetime import date, datetime

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_run_id(run_id: str) -> str:
    """Return a filesystem/object-store safe form of an Airflow run id."""
    cleaned = _UNSAFE.sub("_", run_id.strip())
    if not cleaned:
        raise ValueError("run_id sanitised to an empty string")
    return cleaned


def partition_date_parts(value: date | datetime) -> tuple[str, str, str]:
    """Return zero-padded ``(year, month, day)`` strings for a partition date."""
    if isinstance(value, datetime):
        value = value.date()
    return (f"{value.year:04d}", f"{value.month:02d}", f"{value.day:02d}")


def bronze_object_key(*, dataset: str, partition_date: date | datetime, run_id: str) -> str:
    """Build ``dataset=…/year=…/month=…/day=…/<run_id>.ndjson``."""
    year, month, day = partition_date_parts(partition_date)
    return (
        f"dataset={dataset}/year={year}/month={month}/day={day}/"
        f"{sanitize_run_id(run_id)}.ndjson"
    )


def silver_partition_columns(year: str, month: str, day: str) -> dict[str, str]:
    """Return Hive-style partition columns for a silver row."""
    return {"year": year, "month": month, "day": day}
