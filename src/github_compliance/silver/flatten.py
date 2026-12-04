"""Flatten bronze envelopes into silver row dicts."""

from __future__ import annotations

from typing import Any

from shared.audit import partition_parts_from_closed_at


def _as_mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _org_repo(envelope: dict[str, Any], payload: dict[str, Any]) -> tuple[str, str]:
    organization = envelope.get("owner")
    repository = envelope.get("repo")
    if not organization:
        base = _as_mapping(payload.get("base"))
        repo = _as_mapping(base.get("repo"))
        owner = _as_mapping(repo.get("owner"))
        payload_owner = _as_mapping(payload.get("owner"))
        organization = owner.get("login") or payload_owner.get("login")
    if not repository:
        base = _as_mapping(payload.get("base"))
        repo = _as_mapping(base.get("repo"))
        repository = repo.get("name") or payload.get("name")
    if not isinstance(organization, str) or not isinstance(repository, str):
        raise ValueError("Could not resolve organization/repository for silver row")
    return organization, repository


def flatten_pull_request(envelope: dict[str, Any]) -> dict[str, Any]:
    """Flatten one bronze pull_requests envelope."""
    payload = _as_mapping(envelope.get("payload"))
    organization, repository = _org_repo(envelope, payload)
    user = _as_mapping(payload.get("user"))
    head = _as_mapping(payload.get("head"))
    base = _as_mapping(payload.get("base"))
    closed_at = payload.get("closed_at")
    parts = partition_parts_from_closed_at(closed_at)
    row = {
        "organization": organization,
        "repository": repository,
        "pr_number": int(payload["number"]),
        "pr_id": payload.get("id"),
        "pr_title": payload.get("title"),
        "state": payload.get("state"),
        "author": user.get("login"),
        "author_id": user.get("id"),
        "author_association": payload.get("author_association"),
        "draft": payload.get("draft"),
        "created_at": payload.get("created_at"),
        "updated_at": payload.get("updated_at"),
        "closed_at": closed_at,
        "merged_at": payload.get("merged_at"),
        "base_ref": base.get("ref"),
        "base_sha": base.get("sha"),
        "head_ref": head.get("ref"),
        "head_sha": head.get("sha") or envelope.get("head_sha"),
        "run_id": envelope["run_id"],
        "extracted_at": envelope["extracted_at"],
        "file_location": envelope["file_location"],
    }
    if parts is not None:
        row["year"], row["month"], row["day"] = parts
    return row


def flatten_review(envelope: dict[str, Any]) -> dict[str, Any]:
    """Flatten one bronze reviews envelope."""
    payload = _as_mapping(envelope.get("payload"))
    organization, repository = _org_repo(envelope, payload)
    user = _as_mapping(payload.get("user"))
    return {
        "organization": organization,
        "repository": repository,
        "pr_number": int(envelope["pr_number"]),
        "review_id": payload.get("id"),
        "state": payload.get("state"),
        "submitted_at": payload.get("submitted_at"),
        "commit_id": payload.get("commit_id"),
        "author_association": payload.get("author_association"),
        "is_copilot_code_review": payload.get("is_copilot_code_review"),
        "user_login": user.get("login"),
        "user_id": user.get("id"),
        "run_id": envelope["run_id"],
        "extracted_at": envelope["extracted_at"],
        "file_location": envelope["file_location"],
    }


def flatten_commit(envelope: dict[str, Any]) -> dict[str, Any]:
    """Flatten one bronze pull_request_commits envelope."""
    payload = _as_mapping(envelope.get("payload"))
    organization, repository = _org_repo(envelope, payload)
    commit = _as_mapping(payload.get("commit"))
    author = _as_mapping(payload.get("author"))
    committer = _as_mapping(payload.get("committer"))
    git_author = _as_mapping(commit.get("author"))
    return {
        "organization": organization,
        "repository": repository,
        "pr_number": int(envelope["pr_number"]),
        "sha": payload.get("sha"),
        "message": commit.get("message"),
        "author_login": author.get("login"),
        "author_id": author.get("id"),
        "committer_login": committer.get("login"),
        "committer_id": committer.get("id"),
        "git_author_name": git_author.get("name"),
        "git_author_email": git_author.get("email"),
        "git_author_date": git_author.get("date"),
        "run_id": envelope["run_id"],
        "extracted_at": envelope["extracted_at"],
        "file_location": envelope["file_location"],
    }


def flatten_status_items(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    """Explode combined-status wrapper pages into one row per status."""
    payload = _as_mapping(envelope.get("payload"))
    organization = str(envelope["owner"])
    repository = str(envelope["repo"])
    pr_number = int(envelope["pr_number"])
    statuses = payload.get("statuses")
    if not isinstance(statuses, list):
        return []
    rows: list[dict[str, Any]] = []
    for status in statuses:
        if not isinstance(status, dict):
            continue
        rows.append(
            {
                "organization": organization,
                "repository": repository,
                "pr_number": pr_number,
                "head_sha": envelope.get("head_sha") or payload.get("sha"),
                "status_id": status.get("id"),
                "context": status.get("context"),
                "state": status.get("state"),
                "description": status.get("description"),
                "target_url": status.get("target_url"),
                "created_at": status.get("created_at"),
                "updated_at": status.get("updated_at"),
                "combined_state": payload.get("state"),
                "total_count": payload.get("total_count"),
                "run_id": envelope["run_id"],
                "extracted_at": envelope["extracted_at"],
                "file_location": envelope["file_location"],
            }
        )
    return rows


def required_contexts_from_payload(payload: dict[str, Any]) -> tuple[list[str], str]:
    """Return ``(sorted_contexts, source)`` from a branch_required_checks payload.

    ``source`` is ``ruleset``, ``classic``, ``both``, or ``none``.
    """
    ruleset: set[str] = set()
    classic: set[str] = set()

    rules = payload.get("rules")
    if isinstance(rules, list):
        for rule in rules:
            if not isinstance(rule, dict) or rule.get("type") != "required_status_checks":
                continue
            params = rule.get("parameters")
            if not isinstance(params, dict):
                continue
            items = params.get("required_status_checks")
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                context = item.get("context")
                if isinstance(context, str) and context:
                    ruleset.add(context)

    protection = payload.get("protection")
    if isinstance(protection, dict):
        rsc = protection.get("required_status_checks")
        if isinstance(rsc, dict):
            for context in rsc.get("contexts") or []:
                if isinstance(context, str) and context:
                    classic.add(context)
            for check in rsc.get("checks") or []:
                if not isinstance(check, dict):
                    continue
                context = check.get("context")
                if isinstance(context, str) and context:
                    classic.add(context)

    if ruleset and classic:
        source = "both"
    elif ruleset:
        source = "ruleset"
    elif classic:
        source = "classic"
    else:
        source = "none"
    return sorted(ruleset | classic), source


def flatten_branch_required_checks(envelope: dict[str, Any]) -> dict[str, Any]:
    """Flatten one bronze branch_required_checks envelope."""
    payload = _as_mapping(envelope.get("payload"))
    organization = str(envelope["owner"])
    repository = str(envelope["repo"])
    base_ref = str(envelope["base_ref"])
    contexts, source = required_contexts_from_payload(payload)
    return {
        "organization": organization,
        "repository": repository,
        "base_ref": base_ref,
        "required_checks": contexts,
        "required_checks_source": source,
        "run_id": envelope["run_id"],
        "extracted_at": envelope["extracted_at"],
        "file_location": envelope["file_location"],
    }


def flatten_check_run_items(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    """Explode check-runs wrapper pages into one row per check run."""
    payload = _as_mapping(envelope.get("payload"))
    organization = str(envelope["owner"])
    repository = str(envelope["repo"])
    pr_number = int(envelope["pr_number"])
    check_runs = payload.get("check_runs")
    if not isinstance(check_runs, list):
        return []
    rows: list[dict[str, Any]] = []
    for run in check_runs:
        if not isinstance(run, dict):
            continue
        app = _as_mapping(run.get("app"))
        suite = _as_mapping(run.get("check_suite"))
        rows.append(
            {
                "organization": organization,
                "repository": repository,
                "pr_number": pr_number,
                "head_sha": envelope.get("head_sha") or run.get("head_sha"),
                "check_run_id": run.get("id"),
                "name": run.get("name"),
                "status": run.get("status"),
                "conclusion": run.get("conclusion"),
                "started_at": run.get("started_at"),
                "completed_at": run.get("completed_at"),
                "check_suite_id": suite.get("id"),
                "app_slug": app.get("slug"),
                "app_name": app.get("name"),
                "total_count": payload.get("total_count"),
                "run_id": envelope["run_id"],
                "extracted_at": envelope["extracted_at"],
                "file_location": envelope["file_location"],
            }
        )
    return rows
