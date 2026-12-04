"""Unit tests for extract interval filtering helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from github_compliance.bronze.extract import _is_in_interval, _parse_github_datetime


def test_parse_github_datetime() -> None:
    value = _parse_github_datetime("2026-12-02T12:00:00Z")
    assert value == datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def test_interval_inclusive_start_exclusive_end() -> None:
    start = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
    end = start + timedelta(days=1)
    assert _is_in_interval(start, start, end) is True
    assert _is_in_interval(end - timedelta(seconds=1), start, end) is True
    assert _is_in_interval(end, start, end) is False
    assert _is_in_interval(start - timedelta(seconds=1), start, end) is False
