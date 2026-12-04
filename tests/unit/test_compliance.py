"""Unit tests for compliance domain rules."""

from __future__ import annotations

from github_compliance.domain.bots import is_bot_author
from github_compliance.domain.compliance import (
    code_review_passed,
    evaluate_pr_compliance,
    status_checks_passed,
)
from github_compliance.silver.flatten import required_contexts_from_payload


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


def test_status_checks_empty_required_passes() -> None:
    assert status_checks_passed(check_runs=[], statuses=[], required_checks=set()) is True
    assert (
        status_checks_passed(
            check_runs=[
                {"id": 1, "name": "optional", "status": "completed", "conclusion": "failure"},
            ],
            statuses=[],
            required_checks=set(),
        )
        is True
    )


def test_status_checks_ruleset_only_passing() -> None:
    assert (
        status_checks_passed(
            check_runs=[
                {"id": 1, "name": "ci", "status": "completed", "conclusion": "success"},
                {"id": 2, "name": "optional-fail", "status": "completed", "conclusion": "failure"},
            ],
            statuses=[],
            required_checks={"ci"},
        )
        is True
    )


def test_status_checks_classic_status_context() -> None:
    assert (
        status_checks_passed(
            check_runs=[],
            statuses=[{"id": 9, "state": "success", "context": "ha-bot"}],
            required_checks={"ha-bot"},
        )
        is True
    )


def test_status_checks_missing_required_fails() -> None:
    assert (
        status_checks_passed(
            check_runs=[
                {"id": 1, "name": "ci", "status": "completed", "conclusion": "success"},
            ],
            statuses=[],
            required_checks={"ci", "lint"},
        )
        is False
    )


def test_status_checks_non_required_failure_ignored() -> None:
    assert (
        status_checks_passed(
            check_runs=[
                {"id": 1, "name": "ci", "status": "completed", "conclusion": "success"},
                {"id": 2, "name": "extra", "status": "completed", "conclusion": "failure"},
            ],
            statuses=[{"id": 3, "state": "failure", "context": "noise"}],
            required_checks={"ci"},
        )
        is True
    )


def test_status_checks_rerun_latest_wins() -> None:
    assert (
        status_checks_passed(
            check_runs=[
                {"id": 1, "name": "ci", "status": "completed", "conclusion": "failure"},
                {"id": 2, "name": "ci", "status": "completed", "conclusion": "success"},
            ],
            statuses=[],
            required_checks={"ci"},
        )
        is True
    )


def test_status_checks_name_collision_prefers_check_run() -> None:
    assert (
        status_checks_passed(
            check_runs=[
                {"id": 1, "name": "ha-bot", "status": "completed", "conclusion": "success"},
            ],
            statuses=[{"id": 9, "state": "failure", "context": "ha-bot"}],
            required_checks={"ha-bot"},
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
            required_checks={"ci"},
        )
        is False
    )


def test_required_contexts_union_both_sources() -> None:
    contexts, source = required_contexts_from_payload(
        {
            "rules": [
                {
                    "type": "required_status_checks",
                    "parameters": {
                        "required_status_checks": [
                            {"context": "Lint", "integration_id": 1},
                            {"context": "ha-bot", "integration_id": 2},
                        ]
                    },
                }
            ],
            "protection": {
                "required_status_checks": {
                    "contexts": ["Build frontend"],
                    "checks": [
                        {"context": "Run tests", "app_id": 15368},
                        {"context": "ha-bot", "app_id": 97978},
                    ],
                }
            },
        }
    )
    assert source == "both"
    assert contexts == ["Build frontend", "Lint", "Run tests", "ha-bot"]


def test_required_contexts_none() -> None:
    contexts, source = required_contexts_from_payload({"rules": [], "protection": None})
    assert contexts == []
    assert source == "none"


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
        required_checks={"ci"},
    )
    assert result.is_compliant is True
    assert result.commit_count == 1
