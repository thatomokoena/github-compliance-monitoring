"""Unit tests for shared contract validation."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema.validators import Draft202012Validator

from shared.data_contract import ContractValidator

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "src" / "github_compliance" / "contracts" / "jsonschema"
CONTRACTS_DIR = ROOT / "src" / "github_compliance" / "contracts"


def _envelope(
    *,
    pr_number: int = 1,
    head_sha: str | None = "abc",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "run_id": "manual__test",
        "extracted_at": "2026-12-03T00:00:00+00:00",
        "file_location": "s3://bronze/dataset=x/x.ndjson",
        "owner": "home-assistant",
        "repo": "core",
        "pr_number": pr_number,
        "payload": payload or {},
    }
    if head_sha is not None:
        record["head_sha"] = head_sha
    return record


def _pull_request_payload() -> dict[str, Any]:
    return {
        "id": 1,
        "number": 1,
        "state": "closed",
        "title": "t",
        "created_at": "2026-12-01T00:00:00Z",
        "updated_at": "2026-12-02T00:00:00Z",
        "merged_at": "2026-12-02T00:00:00Z",
        "closed_at": "2026-12-02T00:00:00Z",
        "user": {"login": "u", "id": 1},
        "head": {"sha": "abc", "ref": "f", "repo": None},
        "base": {"ref": "dev", "sha": "def", "repo": {"name": "core"}},
    }


def _review_payload(*, review_id: int = 1, state: str = "APPROVED") -> dict[str, Any]:
    return {
        "id": review_id,
        "state": state,
        "submitted_at": "2026-12-02T00:00:00Z",
        "user": {"login": "r", "id": 2},
    }


def _commit_payload(*, sha: str = "deadbeef") -> dict[str, Any]:
    return {
        "sha": sha,
        "commit": {
            "message": "m",
            "author": {
                "name": "n",
                "email": "e@example.com",
                "date": "2026-12-01T00:00:00Z",
            },
        },
        "author": {"login": "u", "id": 1},
        "committer": {"login": "u", "id": 1},
    }


def _status_payload() -> dict[str, Any]:
    return {
        "state": "success",
        "total_count": 1,
        "sha": "abc",
        "statuses": [
            {
                "id": 1,
                "context": "ci",
                "state": "success",
                "created_at": "2026-12-02T00:00:00Z",
                "updated_at": "2026-12-02T00:00:00Z",
            }
        ],
    }


def _check_runs_payload(
    *,
    conclusion: str | None = "success",
    status: str = "completed",
) -> dict[str, Any]:
    return {
        "total_count": 1,
        "check_runs": [
            {
                "id": 1,
                "name": "tests",
                "status": status,
                "conclusion": conclusion,
                "started_at": "2026-12-02T00:00:00Z",
                "completed_at": "2026-12-02T01:00:00Z",
            }
        ],
    }


def _error_payload() -> dict[str, Any]:
    return {
        "url": "https://api.github.com/repos/home-assistant/core/pulls/1/reviews",
        "status": 404,
        "method": "GET",
        "message": "Not Found",
    }


def _branch_required_checks_payload() -> dict[str, Any]:
    return {
        "rules": [
            {
                "type": "required_status_checks",
                "parameters": {"required_status_checks": [{"context": "ci", "integration_id": 1}]},
            }
        ],
        "protection": {
            "required_status_checks": {
                "contexts": [],
                "checks": [],
            }
        },
    }


def _compliance_row() -> dict[str, Any]:
    return {
        "organization": "home-assistant",
        "repository": "core",
        "pr_number": 1,
        "pr_title": "t",
        "author": "u",
        "merged_at": "2026-12-02T00:00:00Z",
        "code_review_passed": True,
        "status_checks_passed": True,
        "is_compliant": True,
        "is_bot_author": False,
        "approved_review_count": 1,
        "commit_count": 1,
        "required_checks": ["ci"],
        "required_checks_source": "ruleset",
        "run_id": "manual__test",
        "extracted_at": "2026-12-03T00:00:00+00:00",
        "file_location": "s3://bronze/x.ndjson",
    }


VALID_RECORDS: dict[str, dict[str, Any]] = {
    "bronze_pull_requests": _envelope(payload=_pull_request_payload()),
    "bronze_reviews": _envelope(head_sha=None, payload=_review_payload()),
    "bronze_pull_request_commits": _envelope(head_sha=None, payload=_commit_payload()),
    "bronze_commit_statuses": _envelope(payload=_status_payload()),
    "bronze_check_runs": _envelope(payload=_check_runs_payload()),
    "bronze_branch_required_checks": {
        "run_id": "manual__test",
        "extracted_at": "2026-12-03T00:00:00+00:00",
        "file_location": "s3://bronze/dataset=branch_required_checks/x.ndjson",
        "owner": "home-assistant",
        "repo": "core",
        "base_ref": "dev",
        "payload": _branch_required_checks_payload(),
    },
    "bronze_extraction_errors": _envelope(head_sha=None, payload=_error_payload()),
    "silver_pr_compliance": _compliance_row(),
}


@pytest.fixture
def validator() -> ContractValidator:
    return ContractValidator(SCHEMA_DIR)


@pytest.mark.parametrize("dataset", sorted(VALID_RECORDS))
def test_valid_minimal_record(validator: ContractValidator, dataset: str) -> None:
    assert validator.validate_record(dataset, VALID_RECORDS[dataset]) is None


def test_unexpected_review_state_quarantines(validator: ContractValidator) -> None:
    record = _envelope(head_sha=None, payload=_review_payload(state="WEIRD"))
    violation = validator.validate_record("bronze_reviews", record)
    assert violation is not None
    assert "state" in violation.reason


def test_null_check_run_conclusion_passes(validator: ContractValidator) -> None:
    record = _envelope(payload=_check_runs_payload(conclusion=None))
    assert validator.validate_record("bronze_check_runs", record) is None


def test_timestamp_z_and_offset_pass(validator: ContractValidator) -> None:
    for extracted_at in ("2026-12-03T17:42:13Z", "2026-12-03T17:42:13+02:00"):
        record = _envelope(payload=_pull_request_payload())
        record["extracted_at"] = extracted_at
        assert validator.validate_record("bronze_pull_requests", record) is None


def test_nullable_timestamp_null_passes(validator: ContractValidator) -> None:
    payload = _pull_request_payload()
    payload["merged_at"] = None
    payload["closed_at"] = None
    record = _envelope(payload=payload)
    assert validator.validate_record("bronze_pull_requests", record) is None


@pytest.mark.parametrize(
    "bad_value",
    [
        "2026-12-03T17:42:13",
        "2026-12-03",
        1733242933,
    ],
)
def test_invalid_timestamps_fail(validator: ContractValidator, bad_value: object) -> None:
    record = _envelope(payload=_pull_request_payload())
    record["extracted_at"] = bad_value
    violation = validator.validate_record("bronze_pull_requests", record)
    assert violation is not None


def test_missing_date_time_checker_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    schema_path = tmp_path / "bronze_pull_requests.json"
    schema_path.write_text(
        json.dumps({"type": "object", "properties": {}, "required": []}),
        encoding="utf-8",
    )

    class _EmptyChecker:
        checkers: dict[str, object] = {}

    monkeypatch.setattr(Draft202012Validator, "FORMAT_CHECKER", _EmptyChecker())
    with pytest.raises(RuntimeError, match="date-time"):
        ContractValidator(tmp_path)


def test_duplicate_review_id_flagged(validator: ContractValidator) -> None:
    first = _envelope(pr_number=1, head_sha=None, payload=_review_payload(review_id=10))
    second = _envelope(pr_number=1, head_sha=None, payload=_review_payload(review_id=10))
    other_repo = _envelope(pr_number=1, head_sha=None, payload=_review_payload(review_id=10))
    other_repo["repo"] = "android"
    distinct = _envelope(pr_number=1, head_sha=None, payload=_review_payload(review_id=11))

    duplicates = validator.find_duplicates(
        "bronze_reviews",
        [first, second, other_repo, distinct],
    )
    assert len(duplicates) == 2
    assert all("duplicate primary key" in item.reason for item in duplicates)


def test_duplicate_pr_compliance_key(validator: ContractValidator) -> None:
    row = _compliance_row()
    duplicates = validator.find_duplicates("silver_pr_compliance", [row, copy.deepcopy(row)])
    assert len(duplicates) == 2


def test_silver_compliant_row_passes(validator: ContractValidator) -> None:
    assert validator.validate_record("silver_pr_compliance", _compliance_row()) is None


def test_silver_noncompliant_row_passes(validator: ContractValidator) -> None:
    row = _compliance_row()
    row["code_review_passed"] = False
    row["status_checks_passed"] = True
    row["is_compliant"] = False
    row["approved_review_count"] = 0
    assert validator.validate_record("silver_pr_compliance", row) is None


def test_silver_inconsistent_is_compliant_fails(validator: ContractValidator) -> None:
    row = _compliance_row()
    row["is_compliant"] = True
    row["code_review_passed"] = False
    violation = validator.validate_record("silver_pr_compliance", row)
    assert violation is not None


def test_silver_review_passed_requires_approved_count(validator: ContractValidator) -> None:
    row = _compliance_row()
    row["code_review_passed"] = True
    row["status_checks_passed"] = False
    row["is_compliant"] = False
    row["approved_review_count"] = 0
    violation = validator.validate_record("silver_pr_compliance", row)
    assert violation is not None


def test_silver_negative_commit_count_fails(validator: ContractValidator) -> None:
    row = _compliance_row()
    row["commit_count"] = -1
    violation = validator.validate_record("silver_pr_compliance", row)
    assert violation is not None


def test_silver_null_author_fails(validator: ContractValidator) -> None:
    row = _compliance_row()
    row["author"] = None
    violation = validator.validate_record("silver_pr_compliance", row)
    assert violation is not None


def test_contract_yaml_and_jsonschema_aligned() -> None:
    yaml_names = {path.stem for path in CONTRACTS_DIR.glob("*.yaml")}
    json_names = {path.stem for path in SCHEMA_DIR.glob("*.json")}
    assert yaml_names == json_names
    assert "silver_quarantine" not in yaml_names
    for name in sorted(json_names):
        schema = json.loads((SCHEMA_DIR / f"{name}.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
