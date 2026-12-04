"""Unit tests for bronze object-key helpers."""

from __future__ import annotations

from datetime import date

from shared.storage.paths import bronze_object_key, sanitize_run_id


def test_sanitize_run_id() -> None:
    assert sanitize_run_id("manual__2026-12-03T00:00:00+00:00") == (
        "manual__2026-12-03T00_00_00_00_00"
    )


def test_bronze_object_key() -> None:
    key = bronze_object_key(
        dataset="pull_requests",
        partition_date=date(2026, 12, 2),
        run_id="scheduled__2026-12-03T00:00:00+00:00",
    )
    assert key == (
        "dataset=pull_requests/year=2026/month=12/day=02/"
        "scheduled__2026-12-03T00_00_00_00_00.ndjson"
    )
