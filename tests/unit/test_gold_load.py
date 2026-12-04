"""Unit tests for gold load frame prep and upsert."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pandas as pd
import pytest

from github_compliance.gold.load import prepare_gold_frame, upsert_pr_compliance


def _sample_silver_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "organization": "home-assistant",
        "repository": "core",
        "pr_number": 1,
        "pr_title": "Fix light",
        "author": "alice",
        "merged_at": "2026-11-30T12:00:00+00:00",
        "code_review_passed": True,
        "status_checks_passed": True,
        "is_compliant": True,
        "is_bot_author": False,
        "approved_review_count": 1,
        "commit_count": 2,
        "required_checks": ["ci"],
        "required_checks_source": "ruleset",
        "run_id": "run-1",
        "extracted_at": "2026-12-01T00:00:00+00:00",
        "file_location": "s3://bronze/…",
        "processed_at": "2026-12-01T01:00:00+00:00",
        "year": "2026",
        "month": "11",
        "day": "30",
    }
    row.update(overrides)
    return row


def test_prepare_gold_frame_sets_loaded_at_and_drops_partitions() -> None:
    frame = pd.DataFrame([_sample_silver_row()])
    loaded_at = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    out = prepare_gold_frame(frame, loaded_at=loaded_at)
    assert list(out.columns) == [
        "organization",
        "repository",
        "pr_number",
        "pr_title",
        "author",
        "merged_at",
        "code_review_passed",
        "status_checks_passed",
        "is_compliant",
        "is_bot_author",
        "approved_review_count",
        "commit_count",
        "required_checks",
        "required_checks_source",
        "run_id",
        "extracted_at",
        "file_location",
        "processed_at",
        "loaded_at",
    ]
    assert "year" not in out.columns
    assert out.loc[0, "loaded_at"] == loaded_at.isoformat()
    assert out.loc[0, "processed_at"] == "2026-12-01T01:00:00+00:00"


def test_prepare_gold_frame_requires_columns() -> None:
    frame = pd.DataFrame([{"organization": "home-assistant"}])
    with pytest.raises(ValueError, match="missing columns"):
        prepare_gold_frame(frame, loaded_at=datetime.now(tz=UTC))


def test_prepare_gold_frame_rejects_null_processed_at() -> None:
    frame = pd.DataFrame([_sample_silver_row(processed_at=None)])
    with pytest.raises(ValueError, match="processed_at"):
        prepare_gold_frame(frame, loaded_at=datetime.now(tz=UTC))


def test_upsert_pr_compliance_empty_is_noop() -> None:
    conn = MagicMock()
    assert upsert_pr_compliance(conn, pd.DataFrame()) == 0
    conn.cursor.assert_not_called()


def test_upsert_pr_compliance_executes_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = prepare_gold_frame(
        pd.DataFrame([_sample_silver_row(), _sample_silver_row(pr_number=2)]),
        loaded_at=datetime(2026, 12, 4, tzinfo=UTC),
    )
    conn = MagicMock()
    cursor = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor
    calls: list[tuple[object, ...]] = []

    def _fake_batch(cur: object, sql: object, records: object, page_size: int = 100) -> None:
        calls.append((cur, sql, records, page_size))

    monkeypatch.setattr(
        "github_compliance.gold.load.psycopg2.extras.execute_batch",
        _fake_batch,
    )

    assert upsert_pr_compliance(conn, frame) == 2
    assert len(calls) == 1
    assert calls[0][0] is cursor
    assert len(calls[0][2]) == 2  # type: ignore[arg-type]
    conn.commit.assert_called_once()
