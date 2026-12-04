"""Unit tests for compliance domain rules."""

from __future__ import annotations

from github_compliance.domain.bots import is_bot_author
from github_compliance.domain.compliance import (
    code_review_passed,
    evaluate_pr_compliance,
    status_checks_passed,
)


def test_is_bot_author() -> None:
    assert is_bot_author("renovate[bot]") is True
    assert is_bot_author("some-user") is False
    assert is_bot_author(None) is False


def test_code_review_latest_per_reviewer() -> None:
    reviews = [
        {
            "id": 1,
            "state": "APPROVED",
            "submitted_at": "2026-01-01T00:00:00Z",
            "user": {"id": 10, "login": "r1"},
        },
        {
            "id": 2,
            "state": "CHANGES_REQUESTED",
            "submitted_at": "2026-01-02T00:00:00Z",
            "user": {"id": 10, "login": "r1"},
        },
        {
            "id": 3,
            "state": "APPROVED",
            "submitted_at": "2026-01-03T00:00:00Z",
            "user": {"id": 11, "login": "r2"},
        },
        {
            "id": 4,
            "state": "COMMENTED",
            "submitted_at": "2026-01-04T00:00:00Z",
            "user": {"id": 11, "login": "r2"},
        },
    ]
    passed, approved_count = code_review_passed(reviews, author_id=99)
    assert passed is True
    assert approved_count == 2


def test_code_review_excludes_author_and_requires_approval() -> None:
    reviews = [
        {
            "id": 1,
            "state": "APPROVED",
            "submitted_at": "2026-01-01T00:00:00Z",
            "user": {"id": 42, "login": "author"},
        },
        {
            "id": 2,
            "state": "COMMENTED",
            "submitted_at": "2026-01-02T00:00:00Z",
            "user": {"id": 7, "login": "reviewer"},
        },
    ]
    passed, approved_count = code_review_passed(reviews, author_id=42)
    assert passed is False
    assert approved_count == 1


def test_status_checks_require_at_least_one_artefact() -> None:
    assert status_checks_passed(check_runs=[], statuses=[]) is False


def test_status_checks_passing() -> None:
    assert (
        status_checks_passed(
            check_runs=[
                {"id": 1, "name": "ci", "status": "completed", "conclusion": "success"},
                {"id": 2, "name": "lint", "status": "completed", "conclusion": "skipped"},
            ],
            statuses=[{"id": 9, "state": "success", "context": "ha-bot"}],
        )
        is True
    )


def test_status_checks_fail_on_failure_conclusion() -> None:
    assert (
        status_checks_passed(
            check_runs=[
                {"id": 1, "name": "ci", "status": "completed", "conclusion": "failure"},
            ],
            statuses=[],
        )
        is False
    )


def test_evaluate_pr_compliance() -> None:
    result = evaluate_pr_compliance(
        reviews=[
            {
                "id": 1,
                "state": "APPROVED",
                "submitted_at": "2026-01-01T00:00:00Z",
                "user": {"id": 2, "login": "r"},
            }
        ],
        commits=[{"sha": "abc"}],
        check_runs=[
            {"id": 1, "name": "ci", "status": "completed", "conclusion": "success"},
        ],
        statuses=[],
        author_id=1,
    )
    assert result.is_compliant is True
    assert result.commit_count == 1
