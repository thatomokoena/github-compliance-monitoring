"""Unit tests for transform PR attribution and incomplete-extraction reasons."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from github_compliance.silver.transform import (
    SilverTransform,
    pr_key_from_record,
    require_pr_key,
)
from shared.data_contract import ContractViolation


def test_pr_key_from_record_valid() -> None:
    assert pr_key_from_record({"owner": "home-assistant", "repo": "core", "pr_number": 12}) == (
        "home-assistant",
        "core",
        12,
    )


@pytest.mark.parametrize(
    "record",
    [
        {"owner": "", "repo": "core", "pr_number": 1},
        {"owner": "home-assistant", "repo": None, "pr_number": 1},
        {"owner": "home-assistant", "repo": "core", "pr_number": "1"},
        {"owner": "home-assistant", "repo": "core"},
    ],
)
def test_pr_key_from_record_invalid(record: dict[str, object]) -> None:
    assert pr_key_from_record(record) is None  # type: ignore[arg-type]


def test_require_pr_key_raises_when_unattributable() -> None:
    with pytest.raises(ValueError, match="Unattributable"):
        require_pr_key({"owner": "home-assistant"}, context="missing keys")


def test_incomplete_quarantine_uses_url_and_status() -> None:
    transform = SilverTransform.__new__(SilverTransform)
    row = transform._incomplete_quarantine(
        "manual__test",
        {
            "owner": "home-assistant",
            "repo": "core",
            "pr_number": 7,
            "extracted_at": "2026-12-03T00:00:00+00:00",
            "file_location": "s3://bronze/x.ndjson",
            "payload": {
                "url": "https://api.github.com/repos/home-assistant/core/pulls/7/reviews",
                "status": 404,
                "method": "GET",
                "message": "Not Found",
            },
        },
        processed_at=datetime(2026, 12, 3, tzinfo=UTC),
    )
    assert row["reason"] == (
        "incomplete_extraction:https://api.github.com/repos/home-assistant/core/pulls/7/reviews:404"
    )


def test_violation_to_quarantine_preserves_dataset() -> None:
    transform = SilverTransform.__new__(SilverTransform)
    violation = ContractViolation(
        dataset="bronze_reviews",
        reason="payload.state: 'WEIRD' is not one of ...",
        record={
            "owner": "home-assistant",
            "repo": "core",
            "pr_number": 9,
            "extracted_at": "2026-12-03T00:00:00+00:00",
            "file_location": "s3://bronze/x.ndjson",
            "payload": {"id": 1, "state": "WEIRD"},
        },
    )
    row = transform._violation_to_quarantine("manual__test", violation)
    assert row["dataset"] == "bronze_reviews"
    assert row["pr_number"] == 9
    assert "WEIRD" in row["reason"]
