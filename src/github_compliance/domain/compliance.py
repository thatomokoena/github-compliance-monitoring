"""Compliance decision rules for merged pull requests."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

_PASSING_CONCLUSIONS = frozenset({"success", "skipped", "neutral"})
_DECISION_STATES = frozenset({"APPROVED", "CHANGES_REQUESTED", "DISMISSED"})


@dataclass(frozen=True)
class ComplianceResult:
    """Per-PR compliance outcome."""

    code_review_passed: bool
    status_checks_passed: bool
    is_compliant: bool
    approved_review_count: int
    commit_count: int


def parse_github_datetime(value: str | None) -> datetime | None:
    """Parse a GitHub ISO-8601 timestamp."""
    if value is None or value == "":
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def code_review_passed(
    reviews: list[dict[str, Any]],
    *,
    author_id: int | None,
) -> tuple[bool, int]:
    """Evaluate the code-review rule.

    Returns:
        ``(passed, approved_review_count)`` where the count is the raw number of
        ``APPROVED`` reviews (brief metric) and ``passed`` uses latest-per-reviewer
        decision states only.
    """
    approved_review_count = sum(1 for review in reviews if review.get("state") == "APPROVED")

    candidates: list[dict[str, Any]] = []
    for review in reviews:
        user = review.get("user")
        if not isinstance(user, dict) or user.get("id") is None:
            continue
        if author_id is not None and user.get("id") == author_id:
            continue
        state = review.get("state")
        if state == "PENDING" or state not in _DECISION_STATES:
            continue
        if review.get("submitted_at") in (None, ""):
            continue
        candidates.append(review)

    latest_by_reviewer: dict[int, dict[str, Any]] = {}
    for review in sorted(
        candidates,
        key=lambda item: (
            parse_github_datetime(item.get("submitted_at")) or datetime.min,
            int(item.get("id") or 0),
        ),
    ):
        reviewer_id = int(review["user"]["id"])
        latest_by_reviewer[reviewer_id] = review

    passed = any(item.get("state") == "APPROVED" for item in latest_by_reviewer.values())
    return passed, approved_review_count


def status_checks_passed(
    *,
    check_runs: list[dict[str, Any]],
    statuses: list[dict[str, Any]],
) -> bool:
    """Evaluate the status-check rule for one PR's head SHA artefacts."""
    if not check_runs and not statuses:
        return False

    latest_by_name: dict[str, dict[str, Any]] = {}
    for run in sorted(check_runs, key=lambda item: int(item.get("id") or 0)):
        name = run.get("name")
        if not isinstance(name, str) or name == "":
            continue
        latest_by_name[name] = run

    for run in latest_by_name.values():
        if run.get("status") != "completed":
            return False
        if run.get("conclusion") not in _PASSING_CONCLUSIONS:
            return False

    return all(status.get("state") == "success" for status in statuses)


def evaluate_pr_compliance(
    *,
    reviews: list[dict[str, Any]],
    commits: list[dict[str, Any]],
    check_runs: list[dict[str, Any]],
    statuses: list[dict[str, Any]],
    author_id: int | None,
) -> ComplianceResult:
    """Compute compliance flags for one merged PR."""
    review_ok, approved_count = code_review_passed(reviews, author_id=author_id)
    checks_ok = status_checks_passed(check_runs=check_runs, statuses=statuses)
    return ComplianceResult(
        code_review_passed=review_ok,
        status_checks_passed=checks_ok,
        is_compliant=review_ok and checks_ok,
        approved_review_count=approved_count,
        commit_count=len(commits),
    )
