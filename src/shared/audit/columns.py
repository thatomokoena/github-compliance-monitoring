"""Audit-column helpers shared across silver and gold writes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pandas as pd

AUDIT_COLUMNS = (
    "run_id",
    "extracted_at",
    "file_location",
    "processed_at",
    "loaded_at",
)


def add_audit_columns(
    frame: pd.DataFrame,
    *,
    processed_at: datetime | None = None,
    loaded_at: datetime | None = None,
) -> pd.DataFrame:
    """Ensure audit columns exist; set ``processed_at`` / ``loaded_at`` when provided.

    ``run_id``, ``extracted_at``, and ``file_location`` must already be present
    (from the bronze envelope / :class:`~shared.storage.bronze_reader.BronzeReader`).
    Missing required columns raise immediately.
    """
    required = ("run_id", "extracted_at", "file_location")
    missing = [name for name in required if name not in frame.columns]
    if missing:
        raise ValueError(f"Missing required audit columns: {missing}")

    out = frame.copy()
    if processed_at is not None:
        stamp = _as_utc_iso(processed_at)
        out["processed_at"] = stamp
    elif "processed_at" not in out.columns:
        out["processed_at"] = pd.NA

    if loaded_at is not None:
        out["loaded_at"] = _as_utc_iso(loaded_at)
    elif "loaded_at" not in out.columns:
        out["loaded_at"] = pd.NA

    return out


def _as_utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def partition_parts_from_closed_at(closed_at: Any) -> tuple[str, str, str] | None:
    """Return ``(year, month, day)`` from a PR ``closed_at`` value, or ``None``."""
    if closed_at is None or (isinstance(closed_at, float) and pd.isna(closed_at)):
        return None
    if isinstance(closed_at, datetime):
        dt = closed_at
    else:
        text = str(closed_at).replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return (f"{dt.year:04d}", f"{dt.month:02d}", f"{dt.day:02d}")
