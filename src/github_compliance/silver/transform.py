"""Silver transform: validate bronze, flatten, score compliance, write Delta."""

from __future__ import annotations

import json
import logging
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from github_compliance.config import PipelineConfig, load_pipeline_config
from github_compliance.domain import evaluate_pr_compliance, is_bot_author
from github_compliance.silver.flatten import (
    flatten_branch_required_checks,
    flatten_check_run_items,
    flatten_commit,
    flatten_pull_request,
    flatten_review,
    flatten_status_items,
)
from shared.audit import add_audit_columns, partition_parts_from_closed_at
from shared.data_contract import ContractValidator, ContractViolation
from shared.storage import BronzeReader, build_minio_client, merge_dataframe

logger = logging.getLogger(__name__)

CONTRACTS_DIR = Path(__file__).resolve().parents[1] / "contracts" / "jsonschema"

BRONZE_DATASETS = (
    "pull_requests",
    "reviews",
    "pull_request_commits",
    "commit_statuses",
    "check_runs",
    "branch_required_checks",
    "extraction_errors",
)

MERGE_KEYS: dict[str, list[str]] = {
    "pull_requests": ["organization", "repository", "pr_number"],
    "reviews": ["organization", "repository", "pr_number", "review_id"],
    "pull_request_commits": ["organization", "repository", "pr_number", "sha"],
    "commit_statuses": ["organization", "repository", "pr_number", "status_id"],
    "check_runs": ["organization", "repository", "pr_number", "check_run_id"],
    "branch_required_checks": ["organization", "repository", "base_ref"],
    "pr_compliance": ["organization", "repository", "pr_number"],
    "quarantine": [
        "run_id",
        "dataset",
        "organization",
        "repository",
        "pr_number",
        "reason",
    ],
}

PrKey = tuple[str, str, int]
BaseKey = tuple[str, str, str]


def default_contracts_dir() -> Path:
    """Return the packaged JSON Schema directory for this pipeline."""
    return CONTRACTS_DIR


def pr_key_from_record(record: dict[str, Any]) -> PrKey | None:
    """Return ``(owner, repo, pr_number)`` when the record can be attributed to a PR."""
    owner = record.get("owner")
    repo = record.get("repo")
    pr_number = record.get("pr_number")
    if not isinstance(owner, str) or not owner:
        return None
    if not isinstance(repo, str) or not repo:
        return None
    if not isinstance(pr_number, int):
        return None
    return owner, repo, pr_number


def require_pr_key(record: dict[str, Any], *, context: str) -> PrKey:
    """Return a PR key or raise when attribution is impossible."""
    key = pr_key_from_record(record)
    if key is None:
        raise ValueError(
            f"Unattributable contract violation ({context}): "
            "owner/repo/pr_number missing or invalid"
        )
    return key


class SilverTransform:
    """Run one silver transform for a bronze extract result."""

    def __init__(
        self,
        config: PipelineConfig,
        *,
        contracts_dir: Path | None = None,
    ) -> None:
        self._config = config
        self._minio = build_minio_client(config.storage)
        self._reader = BronzeReader(self._minio, bucket=config.storage.bronze_bucket)
        self._validator = ContractValidator(contracts_dir or default_contracts_dir())

    def run(self, extract_meta: dict[str, Any]) -> dict[str, Any]:
        """Transform bronze URIs from extract XCom into silver Delta tables."""
        run_id = str(extract_meta["run_id"])
        bronze_uris: dict[str, str] = dict(extract_meta.get("bronze_uris") or {})
        processed_at = datetime.now(tz=UTC)

        envelopes: dict[str, list[dict[str, Any]]] = {}
        quarantine_rows: list[dict[str, Any]] = []
        incomplete_keys: set[PrKey] = set()

        for dataset in BRONZE_DATASETS:
            uri = bronze_uris.get(dataset)
            if uri is None:
                envelopes[dataset] = []
                continue
            raw = self._reader.read_uri(uri)
            contract_name = f"bronze_{dataset}"
            valid, schema_violations = self._validator.partition(contract_name, raw)
            duplicate_violations = self._validator.find_duplicates(contract_name, valid)
            if duplicate_violations:
                duplicate_ids = {id(v.record) for v in duplicate_violations}
                valid = [row for row in valid if id(row) not in duplicate_ids]
            envelopes[dataset] = valid
            for violation in (*schema_violations, *duplicate_violations):
                if dataset == "branch_required_checks":
                    quarantine_rows.append(self._violation_to_quarantine(run_id, violation))
                    continue
                incomplete_keys.add(require_pr_key(violation.record, context=violation.reason))
                quarantine_rows.append(self._violation_to_quarantine(run_id, violation))

        # Incomplete child extractions are never scored.
        for row in envelopes.get("extraction_errors", []):
            incomplete_keys.add(require_pr_key(row, context="extraction_errors"))
            quarantine_rows.append(
                self._incomplete_quarantine(run_id, row, processed_at=processed_at)
            )

        pr_rows = [flatten_pull_request(env) for env in envelopes["pull_requests"]]
        review_rows = [flatten_review(env) for env in envelopes["reviews"]]
        commit_rows = [flatten_commit(env) for env in envelopes["pull_request_commits"]]
        branch_rows = [
            flatten_branch_required_checks(env)
            for env in envelopes.get("branch_required_checks", [])
        ]
        branch_rows = _dedupe(branch_rows, ("organization", "repository", "base_ref"))

        status_rows: list[dict[str, Any]] = []
        for env in envelopes["commit_statuses"]:
            status_rows.extend(flatten_status_items(env))
        status_rows = _dedupe(status_rows, ("organization", "repository", "pr_number", "status_id"))

        check_rows: list[dict[str, Any]] = []
        for env in envelopes["check_runs"]:
            check_rows.extend(flatten_check_run_items(env))
        check_rows = _dedupe(
            check_rows,
            ("organization", "repository", "pr_number", "check_run_id"),
        )

        # Attach silver partition columns from parent PR closed_at.
        closed_at_by_pr = {
            (row["organization"], row["repository"], row["pr_number"]): row.get("closed_at")
            for row in pr_rows
        }
        for collection in (review_rows, commit_rows, status_rows, check_rows):
            for row in collection:
                key = (row["organization"], row["repository"], row["pr_number"])
                parts = partition_parts_from_closed_at(closed_at_by_pr.get(key))
                if parts is not None:
                    row["year"], row["month"], row["day"] = parts

        required_by_base: dict[BaseKey, dict[str, Any]] = {
            (row["organization"], row["repository"], row["base_ref"]): row for row in branch_rows
        }

        # Missing/malformed required-check data quarantines every PR on that base.
        for pr in pr_rows:
            base_ref = pr.get("base_ref")
            if not isinstance(base_ref, str) or not base_ref:
                incomplete_keys.add((pr["organization"], pr["repository"], int(pr["pr_number"])))
                quarantine_rows.append(
                    {
                        "run_id": run_id,
                        "dataset": "branch_required_checks",
                        "organization": pr["organization"],
                        "repository": pr["repository"],
                        "pr_number": pr["pr_number"],
                        "reason": "missing_base_ref",
                        "extracted_at": pr.get("extracted_at"),
                        "file_location": pr.get("file_location"),
                        "payload_json": "{}",
                    }
                )
                continue
            base_key = (pr["organization"], pr["repository"], base_ref)
            if base_key not in required_by_base:
                incomplete_keys.add((pr["organization"], pr["repository"], int(pr["pr_number"])))
                quarantine_rows.append(
                    {
                        "run_id": run_id,
                        "dataset": "branch_required_checks",
                        "organization": pr["organization"],
                        "repository": pr["repository"],
                        "pr_number": pr["pr_number"],
                        "reason": f"missing_branch_required_checks:{base_ref}",
                        "extracted_at": pr.get("extracted_at"),
                        "file_location": pr.get("file_location"),
                        "payload_json": "{}",
                    }
                )

        reviews_by_pr: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
        for row in review_rows:
            reviews_by_pr[(row["organization"], row["repository"], row["pr_number"])].append(
                {
                    "id": row.get("review_id"),
                    "state": row.get("state"),
                    "submitted_at": row.get("submitted_at"),
                    "user": {"id": row.get("user_id"), "login": row.get("user_login")},
                }
            )

        commits_by_pr: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
        for row in commit_rows:
            commits_by_pr[(row["organization"], row["repository"], row["pr_number"])].append(row)

        statuses_by_pr: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
        for row in status_rows:
            statuses_by_pr[(row["organization"], row["repository"], row["pr_number"])].append(row)

        checks_by_pr: dict[tuple[str, str, int], list[dict[str, Any]]] = defaultdict(list)
        for row in check_rows:
            checks_by_pr[(row["organization"], row["repository"], row["pr_number"])].append(row)

        compliance_rows: list[dict[str, Any]] = []
        for pr in pr_rows:
            key = (pr["organization"], pr["repository"], pr["pr_number"])
            if key in incomplete_keys:
                continue
            if pr.get("merged_at") in (None, ""):
                continue

            base_ref = pr["base_ref"]
            assert isinstance(base_ref, str)
            required_row = required_by_base[(pr["organization"], pr["repository"], base_ref)]
            required_checks = set(required_row["required_checks"])
            required_source = str(required_row["required_checks_source"])

            commits = commits_by_pr.get(key, [])
            if len(commits) >= 250:
                logger.warning(
                    "PR commit list hit GitHub 250 cap org=%s repo=%s pr=%s",
                    pr["organization"],
                    pr["repository"],
                    pr["pr_number"],
                    extra={"event": "transform.commit_cap", "pipeline": "github_compliance"},
                )

            result = evaluate_pr_compliance(
                reviews=reviews_by_pr.get(key, []),
                commits=commits,
                check_runs=checks_by_pr.get(key, []),
                statuses=statuses_by_pr.get(key, []),
                author_id=pr.get("author_id") if isinstance(pr.get("author_id"), int) else None,
                required_checks=required_checks,
            )
            parts = partition_parts_from_closed_at(pr.get("closed_at"))
            author = pr.get("author")
            author_str = author if isinstance(author, str) else ""
            title = pr.get("pr_title")
            title_str = title if isinstance(title, str) else ""
            compliance_row: dict[str, Any] = {
                "organization": pr["organization"],
                "repository": pr["repository"],
                "pr_number": pr["pr_number"],
                "pr_title": title_str,
                "author": author_str,
                "merged_at": pr.get("merged_at"),
                "code_review_passed": result.code_review_passed,
                "status_checks_passed": result.status_checks_passed,
                "is_compliant": result.is_compliant,
                "is_bot_author": is_bot_author(author_str or None),
                "approved_review_count": result.approved_review_count,
                "commit_count": result.commit_count,
                "required_checks": sorted(required_checks),
                "required_checks_source": required_source,
                "run_id": pr["run_id"],
                "extracted_at": pr["extracted_at"],
                "file_location": pr["file_location"],
            }
            if parts is not None:
                compliance_row["year"], compliance_row["month"], compliance_row["day"] = parts
            compliance_rows.append(compliance_row)

        self._assert_pr_compliance(compliance_rows)

        write_stats: dict[str, Any] = {}
        tables = {
            "pull_requests": pr_rows,
            "reviews": review_rows,
            "pull_request_commits": commit_rows,
            "commit_statuses": status_rows,
            "check_runs": check_rows,
            "branch_required_checks": branch_rows,
            "pr_compliance": compliance_rows,
            "quarantine": quarantine_rows,
        }
        for dataset, rows in tables.items():
            frame = pd.DataFrame(rows)
            if not frame.empty:
                frame = add_audit_columns(frame, processed_at=processed_at)
            write_stats[dataset] = merge_dataframe(
                self._config.storage,
                dataset=dataset,
                frame=frame,
                merge_keys=MERGE_KEYS[dataset],
            )

        total = len(compliance_rows)
        compliant = sum(1 for row in compliance_rows if row["is_compliant"])
        rate = (compliant / total) if total else 0.0
        violations_by_repo: dict[str, int] = defaultdict(int)
        for row in compliance_rows:
            if not row["is_compliant"]:
                violations_by_repo[str(row["repository"])] += 1

        summary = {
            "total_prs": total,
            "compliant_prs": compliant,
            "compliance_rate": rate,
            "violations_by_repository": dict(sorted(violations_by_repo.items())),
            "quarantine_rows": len(quarantine_rows),
            "incomplete_prs": len(incomplete_keys),
        }
        logger.info(
            "transform complete run_id=%s total_prs=%s compliant=%s rate=%.4f "
            "quarantine=%s incomplete_prs=%s",
            run_id,
            total,
            compliant,
            rate,
            len(quarantine_rows),
            len(incomplete_keys),
            extra={
                "event": "transform.complete",
                "pipeline": "github_compliance",
                "job_id": run_id,
                **summary,
            },
        )
        return {
            "run_id": run_id,
            "data_interval_start": extract_meta.get("data_interval_start"),
            "data_interval_end": extract_meta.get("data_interval_end"),
            "summary": summary,
            "write_stats": write_stats,
        }

    def _assert_pr_compliance(self, rows: list[dict[str, Any]]) -> None:
        """Fail the task when our own compliance output violates its contract."""
        for row in rows:
            violation = self._validator.validate_record("silver_pr_compliance", row)
            if violation is not None:
                raise ValueError(f"silver_pr_compliance contract violation: {violation.reason}")
        duplicates = self._validator.find_duplicates("silver_pr_compliance", rows)
        if duplicates:
            raise ValueError(f"silver_pr_compliance duplicate primary key: {duplicates[0].reason}")

    def _violation_to_quarantine(
        self,
        run_id: str,
        violation: ContractViolation,
    ) -> dict[str, Any]:
        record = violation.record
        return {
            "run_id": run_id,
            "dataset": violation.dataset,
            "organization": record.get("owner") or "",
            "repository": record.get("repo") or "",
            "pr_number": record.get("pr_number") if record.get("pr_number") is not None else -1,
            "reason": violation.reason,
            "extracted_at": record.get("extracted_at"),
            "file_location": record.get("file_location"),
            "payload_json": json.dumps(record.get("payload"), default=str),
        }

    def _incomplete_quarantine(
        self,
        run_id: str,
        envelope: dict[str, Any],
        *,
        processed_at: datetime,
    ) -> dict[str, Any]:
        del processed_at  # applied uniformly when writing quarantine
        raw_payload = envelope.get("payload")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
        reason = f"incomplete_extraction:{payload.get('url')}:{payload.get('status')}"
        return {
            "run_id": run_id,
            "dataset": "extraction_errors",
            "organization": envelope.get("owner") or "",
            "repository": envelope.get("repo") or "",
            "pr_number": envelope.get("pr_number") if envelope.get("pr_number") is not None else -1,
            "reason": reason,
            "extracted_at": envelope.get("extracted_at"),
            "file_location": envelope.get("file_location"),
            "payload_json": json.dumps(payload, default=str),
        }


def _dedupe(
    rows: list[dict[str, Any]],
    keys: tuple[str, ...],
) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        fingerprint = tuple(row.get(key) for key in keys)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        out.append(row)
    return out


def run_transform_from_extract_meta(extract_meta: dict[str, Any]) -> dict[str, Any]:
    """Airflow task entrypoint for transform."""
    config_path = os.environ.get("PIPELINE_CONFIG_PATH")
    if config_path is None or not config_path.strip():
        raise RuntimeError("PIPELINE_CONFIG_PATH is required")
    config = load_pipeline_config(Path(config_path))
    return SilverTransform(config).run(extract_meta)
