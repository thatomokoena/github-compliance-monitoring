"""Unit tests for audit column helper."""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

from shared.audit import add_audit_columns


def test_add_audit_columns_sets_processed_at() -> None:
    frame = pd.DataFrame(
        [
            {
                "run_id": "r1",
                "extracted_at": "2026-12-03T00:00:00+00:00",
                "file_location": "s3://bronze/x.ndjson",
            }
        ]
    )
    out = add_audit_columns(frame, processed_at=datetime(2026, 12, 4, tzinfo=UTC))
    assert out.loc[0, "processed_at"].startswith("2026-12-04")
    assert pd.isna(out.loc[0, "loaded_at"])


def test_add_audit_columns_requires_bronze_fields() -> None:
    with pytest.raises(ValueError, match="Missing required audit columns"):
        add_audit_columns(pd.DataFrame([{"run_id": "r1"}]))
