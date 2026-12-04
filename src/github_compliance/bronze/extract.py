"""Bronze extract: pull GitHub PR data into MinIO NDJSON."""

from __future__ import annotations

import io
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from github_compliance.api import GitHubAPIError, GitHubClient, NotFoundError
from github_compliance.config import PipelineConfig, load_pipeline_config
from github_compliance.orchestration import DATA_INTERVAL
from shared.api.http_client import header_get
from shared.storage import BronzeReader, NdjsonBronzeWriter, build_minio_client

REPOS_ETAG_OBJECT_KEY = "meta/repositories.etag"

logger = logging.getLogger(__name__)

NON_RETRYABLE_CHILD_STATUSES = frozenset({404, 409, 422})

DATASETS = (
    "repositories",  # Org repos (forks excluded); decides which repos are scanned
    "pull_requests",  # Closed PRs updated in the window; source of head.sha
    "reviews",  # PR reviews; code-review compliance rule
    "pull_request_commits",  # PR commits; commit count and commit authors
    "commit_statuses",  # Legacy commit statuses on head.sha; status-check rule
    "check_runs",  # GitHub Actions check runs on head.sha; status-check rule
    "branch_required_checks",  # Rulesets + classic protection required checks per base.ref
    "extraction_errors",  # Child API 4xx failures; PR quarantined as incomplete
)


@dataclass
class ExtractResult:
    """Small XCom metadata returned by the extract task."""

    run_id: str
    data_interval_start: str
    data_interval_end: str
    api_calls: int
    rate_limit_remaining: int | None
    repos: int
    prs: int
    rejected: int
    duration_seconds: float = 0.0
    bronze_uris: dict[str, str] = field(default_factory=dict)
    line_counts: dict[str, int] = field(default_factory=dict)

    def to_xcom(self) -> dict[str, Any]:
        """Serialize for Airflow XCom (JSON-friendly)."""
        return {
            "run_id": self.run_id,
            "data_interval_start": self.data_interval_start,
            "data_interval_end": self.data_interval_end,
            "api_calls": self.api_calls,
            "rate_limit_remaining": self.rate_limit_remaining,
            "repos": self.repos,
            "prs": self.prs,
            "rejected": self.rejected,
            "duration_seconds": self.duration_seconds,
            "bronze_uris": self.bronze_uris,
            "line_counts": self.line_counts,
        }


def _parse_github_datetime(value: str | None) -> datetime | None:
    if value is None or value == "":
        return None
    # GitHub returns ISO-8601 with Z.
    normalised = value.replace("Z", "+00:00")
    return datetime.fromisoformat(normalised)


def _envelope(
    *,
    run_id: str,
    extracted_at: str,
    payload: Any,
    owner: str | None = None,
    repo: str | None = None,
    pr_number: int | None = None,
    head_sha: str | None = None,
    base_ref: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "run_id": run_id,
        "extracted_at": extracted_at,
        "payload": payload,
    }
    if owner is not None:
        row["owner"] = owner
    if repo is not None:
        row["repo"] = repo
    if pr_number is not None:
        row["pr_number"] = pr_number
    if head_sha is not None:
        row["head_sha"] = head_sha
    if base_ref is not None:
        row["base_ref"] = base_ref
    return row


def _is_in_interval(
    updated_at: datetime | None,
    start: datetime,
    end: datetime,
) -> bool | None:
    """Return True if in [start, end), False if outside, None if missing."""
    if updated_at is None:
        return None
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    return start <= updated_at < end


class BronzeExtract:
    """Run one incremental bronze extraction for a data interval."""

    def __init__(
        self,
        config: PipelineConfig,
        *,
        client: GitHubClient | None = None,
    ) -> None:
        self._config = config
        self._owns_client = client is None
        self._client = client or GitHubClient(config.github)
        self._minio = build_minio_client(config.storage)
        self._writers: dict[str, NdjsonBronzeWriter] = {}
        self._rejected = 0
        self._prs = 0
        self._repos = 0
        self._rate_limit_remaining: int | None = None
        # (owner, repo, base_ref) -> PR numbers that used this base in the run.
        self._prs_by_base: dict[tuple[str, str, str], list[int]] = {}
        self._state_lock = threading.Lock()
        self._executor = ThreadPoolExecutor(
            max_workers=config.github.concurrency.max_workers
        )
        self._child_futures: list[Any] = []

    def close(self) -> None:
        """Shut down the worker pool and close the GitHub client when owned."""
        self._executor.shutdown(wait=True, cancel_futures=False)
        if self._owns_client:
            self._client.close()

    def run(
        self,
        *,
        run_id: str,
        data_interval_start: datetime,
        data_interval_end: datetime,
    ) -> ExtractResult:
        """Extract datasets for ``[data_interval_start, data_interval_end)``."""
        if data_interval_start.tzinfo is None or data_interval_end.tzinfo is None:
            raise ValueError("data_interval_start/end must be timezone-aware")

        logger.info(
            "START extract run_id=%s interval=[%s, %s)",
            run_id,
            data_interval_start.isoformat(),
            data_interval_end.isoformat(),
            extra={
                "event": "extract.started",
                "job_id": run_id,
                "pipeline": "github_compliance",
            },
        )
        started = time.perf_counter()

        partition_date = data_interval_start.date()
        bucket = self._config.storage.bronze_bucket
        for dataset in DATASETS:
            self._writers[dataset] = NdjsonBronzeWriter(
                self._minio,
                bucket=bucket,
                dataset=dataset,
                partition_date=partition_date,
                run_id=run_id,
            )

        try:
            repos = self._extract_repositories(run_id=run_id)
            self._repos = len(repos)
            for owner, repo_name in repos:
                self._extract_repo_prs(
                    run_id=run_id,
                    owner=owner,
                    repo=repo_name,
                    start=data_interval_start,
                    end=data_interval_end,
                )
            self._await_child_futures()
            self._extract_branch_required_checks(run_id=run_id)

            bronze_uris: dict[str, str] = {}
            line_counts: dict[str, int] = {}
            for dataset, writer in self._writers.items():
                bronze_uris[dataset] = writer.finalize()
                line_counts[dataset] = writer.line_count

            duration_seconds = time.perf_counter() - started
            result = ExtractResult(
                run_id=run_id,
                data_interval_start=data_interval_start.isoformat(),
                data_interval_end=data_interval_end.isoformat(),
                api_calls=self._client.request_count,
                rate_limit_remaining=self._rate_limit_remaining,
                repos=self._repos,
                prs=self._prs,
                rejected=self._rejected,
                duration_seconds=duration_seconds,
                bronze_uris=bronze_uris,
                line_counts=line_counts,
            )
            logger.info(
                "SUCCESS job_id=%s repos=%s prs=%s api_calls=%s rejected=%s "
                "remaining=%s duration_seconds=%.2f",
                run_id,
                result.repos,
                result.prs,
                result.api_calls,
                result.rejected,
                result.rate_limit_remaining,
                result.duration_seconds,
                extra={
                    "event": "extract.completed",
                    "job_id": run_id,
                    "pipeline": "github_compliance",
                    "duration_seconds": result.duration_seconds,
                },
            )
            return result
        except Exception:
            for writer in self._writers.values():
                writer.abort()
            logger.exception(
                "FAILED extract run_id=%s",
                run_id,
                extra={"event": "extract.failed", "job_id": run_id},
            )
            raise

    def _extract_repositories(self, *, run_id: str) -> list[tuple[str, str]]:
        org = self._config.github.organization
        per_page = self._config.github.per_page
        selected: list[tuple[str, str]] = []
        extracted_at = datetime.now(tz=UTC).isoformat()
        path = f"/orgs/{org}/repos"
        params: dict[str, str | int] = {"type": "sources", "per_page": per_page}
        stored_etag = self._load_repos_etag()

        first = self._client.get(path, params=params, etag=stored_etag)
        self._set_rate_limit_remaining(first.rate_limit.remaining)
        if first.status_code == 304:
            logger.info(
                "repositories list not modified (304); reusing prior bronze",
                extra={"event": "extract.repos_not_modified", "job_id": run_id},
            )
            return self._repos_from_latest_bronze(org=org)

        response_etag = header_get(first.headers, "etag")
        pages = [first]
        next_url = self._client.next_page_url(first.headers)
        while next_url is not None:
            page = self._client.get(next_url, params=None)
            self._set_rate_limit_remaining(page.rate_limit.remaining)
            pages.append(page)
            next_url = self._client.next_page_url(page.headers)

        for page in pages:
            if not isinstance(page.body, list):
                raise GitHubAPIError(
                    "Expected repositories array",
                    method="GET",
                    url=page.url,
                    status_code=page.status_code,
                )
            for item in page.body:
                if not isinstance(item, dict):
                    continue
                self._writers["repositories"].write_envelope(
                    _envelope(
                        run_id=run_id,
                        extracted_at=extracted_at,
                        owner=org,
                        payload=item,
                    )
                )
                if item.get("archived") is True:
                    continue
                name = item.get("name")
                owner_login = ((item.get("owner") or {}) or {}).get("login") or org
                if isinstance(name, str) and name:
                    selected.append((str(owner_login), name))

        if response_etag is not None and response_etag.strip():
            self._store_repos_etag(response_etag.strip())
        return selected

    def _extract_repo_prs(
        self,
        *,
        run_id: str,
        owner: str,
        repo: str,
        start: datetime,
        end: datetime,
    ) -> None:
        per_page = self._config.github.per_page
        path = f"/repos/{owner}/{repo}/pulls"
        stop_repo = False

        for page in self._client.get_paginated_pages(
            path,
            params={
                "state": "closed",
                "sort": "updated",
                "direction": "desc",
                "per_page": per_page,
            },
        ):
            self._set_rate_limit_remaining(page.rate_limit.remaining)
            if not isinstance(page.body, list):
                raise GitHubAPIError(
                    "Expected pull_requests array",
                    method="GET",
                    url=page.url,
                    status_code=page.status_code,
                )
            if not page.body:
                break

            for raw in page.body:
                if not isinstance(raw, dict):
                    continue
                updated_at = _parse_github_datetime(
                    raw.get("updated_at") if isinstance(raw.get("updated_at"), str) else None
                )
                in_window = _is_in_interval(updated_at, start, end)
                if in_window is False and updated_at is not None and updated_at < start:
                    # Sorted desc: older than window start ⇒ stop paging this repo.
                    stop_repo = True
                    break
                if in_window is not True:
                    continue

                number = raw.get("number")
                head = raw.get("head") if isinstance(raw.get("head"), dict) else {}
                head_sha = head.get("sha") if isinstance(head, dict) else None
                base = raw.get("base") if isinstance(raw.get("base"), dict) else {}
                base_ref = base.get("ref") if isinstance(base, dict) else None
                if not isinstance(number, int) or not isinstance(head_sha, str):
                    continue
                if not isinstance(base_ref, str) or not base_ref:
                    continue

                extracted_at = datetime.now(tz=UTC).isoformat()
                self._writers["pull_requests"].write_envelope(
                    _envelope(
                        run_id=run_id,
                        extracted_at=extracted_at,
                        owner=owner,
                        repo=repo,
                        pr_number=number,
                        head_sha=head_sha,
                        payload=raw,
                    )
                )
                with self._state_lock:
                    self._prs += 1
                    self._prs_by_base.setdefault((owner, repo, base_ref), []).append(
                        number
                    )
                self._child_futures.append(
                    self._executor.submit(
                        self._extract_pr_children,
                        run_id=run_id,
                        owner=owner,
                        repo=repo,
                        pr_number=number,
                        head_sha=head_sha,
                    )
                )

            if stop_repo:
                break

    def _await_child_futures(self) -> None:
        """Wait for submitted PR-child jobs; raise the first failure."""
        futures = list(self._child_futures)
        self._child_futures.clear()
        for future in as_completed(futures):
            future.result()

    def _extract_branch_required_checks(self, *, run_id: str) -> None:
        """Fetch rulesets + classic protection once per (owner, repo, base_ref)."""
        bases = sorted(self._prs_by_base)
        if not bases:
            return
        futures = [
            self._executor.submit(
                self._extract_one_branch_required_checks,
                run_id=run_id,
                owner=owner,
                repo=repo,
                base_ref=base_ref,
            )
            for owner, repo, base_ref in bases
        ]
        for future in as_completed(futures):
            future.result()

    def _extract_one_branch_required_checks(
        self,
        *,
        run_id: str,
        owner: str,
        repo: str,
        base_ref: str,
    ) -> None:
        try:
            rules_page = self._client.get(f"/repos/{owner}/{repo}/rules/branches/{base_ref}")
            self._set_rate_limit_remaining(rules_page.rate_limit.remaining)
            branch_page = self._client.get(f"/repos/{owner}/{repo}/branches/{base_ref}")
            self._set_rate_limit_remaining(branch_page.rate_limit.remaining)
        except (NotFoundError, GitHubAPIError) as exc:
            pr_numbers = list(self._prs_by_base[(owner, repo, base_ref)])
            for pr_number in pr_numbers:
                handled = self._handle_child_error(
                    exc,
                    run_id=run_id,
                    owner=owner,
                    repo=repo,
                    pr_number=pr_number,
                )
                if not handled:
                    raise
            return

        rules_body = rules_page.body
        if not isinstance(rules_body, list):
            raise GitHubAPIError(
                "Expected rules array for branch_required_checks",
                method="GET",
                url=rules_page.url,
                status_code=rules_page.status_code,
            )
        branch_body = branch_page.body
        if not isinstance(branch_body, dict):
            raise GitHubAPIError(
                "Expected branch object for branch_required_checks",
                method="GET",
                url=branch_page.url,
                status_code=branch_page.status_code,
            )
        protection = branch_body.get("protection")
        if protection is not None and not isinstance(protection, dict):
            raise GitHubAPIError(
                "Expected branch.protection object or null",
                method="GET",
                url=branch_page.url,
                status_code=branch_page.status_code,
            )
        extracted_at = datetime.now(tz=UTC).isoformat()
        self._writers["branch_required_checks"].write_envelope(
            _envelope(
                run_id=run_id,
                extracted_at=extracted_at,
                owner=owner,
                repo=repo,
                base_ref=base_ref,
                payload={
                    "rules": rules_body,
                    "protection": protection,
                },
            )
        )

    def _extract_pr_children(
        self,
        *,
        run_id: str,
        owner: str,
        repo: str,
        pr_number: int,
        head_sha: str,
    ) -> None:
        per_page = self._config.github.per_page
        self._extract_array_child(
            run_id=run_id,
            dataset="reviews",
            path=f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
            params={"per_page": per_page},
            owner=owner,
            repo=repo,
            pr_number=pr_number,
        )
        self._extract_array_child(
            run_id=run_id,
            dataset="pull_request_commits",
            path=f"/repos/{owner}/{repo}/pulls/{pr_number}/commits",
            params={"per_page": per_page},
            owner=owner,
            repo=repo,
            pr_number=pr_number,
        )
        self._extract_wrapper_child(
            run_id=run_id,
            dataset="commit_statuses",
            path=f"/repos/{owner}/{repo}/commits/{head_sha}/status",
            params={"per_page": per_page},
            owner=owner,
            repo=repo,
            pr_number=pr_number,
            head_sha=head_sha,
        )
        self._extract_wrapper_child(
            run_id=run_id,
            dataset="check_runs",
            path=f"/repos/{owner}/{repo}/commits/{head_sha}/check-runs",
            params={"filter": "latest", "per_page": per_page},
            owner=owner,
            repo=repo,
            pr_number=pr_number,
            head_sha=head_sha,
        )

    def _extract_array_child(
        self,
        *,
        run_id: str,
        dataset: str,
        path: str,
        params: dict[str, str | int],
        owner: str,
        repo: str,
        pr_number: int,
    ) -> None:
        try:
            for page in self._client.get_paginated_pages(path, params=params):
                self._set_rate_limit_remaining(page.rate_limit.remaining)
                extracted_at = datetime.now(tz=UTC).isoformat()
                if not isinstance(page.body, list):
                    raise GitHubAPIError(
                        f"Expected array for {dataset}",
                        method="GET",
                        url=page.url,
                        status_code=page.status_code,
                    )
                for item in page.body:
                    self._writers[dataset].write_envelope(
                        _envelope(
                            run_id=run_id,
                            extracted_at=extracted_at,
                            owner=owner,
                            repo=repo,
                            pr_number=pr_number,
                            payload=item,
                        )
                    )
        except (NotFoundError, GitHubAPIError) as exc:
            handled = self._handle_child_error(
                exc,
                run_id=run_id,
                owner=owner,
                repo=repo,
                pr_number=pr_number,
            )
            if handled:
                return
            raise

    def _extract_wrapper_child(
        self,
        *,
        run_id: str,
        dataset: str,
        path: str,
        params: dict[str, str | int],
        owner: str,
        repo: str,
        pr_number: int,
        head_sha: str,
    ) -> None:
        try:
            for page in self._client.get_paginated_pages(path, params=params):
                self._set_rate_limit_remaining(page.rate_limit.remaining)
                extracted_at = datetime.now(tz=UTC).isoformat()
                self._writers[dataset].write_envelope(
                    _envelope(
                        run_id=run_id,
                        extracted_at=extracted_at,
                        owner=owner,
                        repo=repo,
                        pr_number=pr_number,
                        head_sha=head_sha,
                        payload=page.body,
                    )
                )
        except (NotFoundError, GitHubAPIError) as exc:
            if self._handle_child_error(
                exc,
                run_id=run_id,
                owner=owner,
                repo=repo,
                pr_number=pr_number,
                head_sha=head_sha,
            ):
                return
            raise

    def _handle_child_error(
        self,
        exc: GitHubAPIError,
        *,
        run_id: str,
        owner: str,
        repo: str,
        pr_number: int,
        head_sha: str | None = None,
    ) -> bool:
        status = exc.status_code
        if status is None or status not in NON_RETRYABLE_CHILD_STATUSES:
            return False
        extracted_at = datetime.now(tz=UTC).isoformat()
        self._writers["extraction_errors"].write_envelope(
            _envelope(
                run_id=run_id,
                extracted_at=extracted_at,
                owner=owner,
                repo=repo,
                pr_number=pr_number,
                head_sha=head_sha,
                payload={
                    "url": exc.url,
                    "status": status,
                    "method": exc.method,
                    "message": str(exc),
                },
            )
        )
        with self._state_lock:
            self._rejected += 1
        logger.warning(
            "Child endpoint non-retryable status=%s url=%s pr=%s/%s#%s",
            status,
            exc.url,
            owner,
            repo,
            pr_number,
            extra={
                "event": "extract.child_quarantined",
                "job_id": run_id,
                "status_code": status,
            },
        )
        return True

    def _set_rate_limit_remaining(self, remaining: int | None) -> None:
        with self._state_lock:
            self._rate_limit_remaining = remaining

    def _load_repos_etag(self) -> str | None:
        bucket = self._config.storage.bronze_bucket
        try:
            response = self._minio.get_object(bucket, REPOS_ETAG_OBJECT_KEY)
        except Exception:
            return None
        try:
            text = response.read().decode("utf-8").strip()
        finally:
            response.close()
            response.release_conn()
        return text or None

    def _store_repos_etag(self, etag: str) -> None:
        bucket = self._config.storage.bronze_bucket
        payload = etag.encode("utf-8")
        self._minio.put_object(
            bucket,
            REPOS_ETAG_OBJECT_KEY,
            io.BytesIO(payload),
            length=len(payload),
            content_type="text/plain",
        )

    def _repos_from_latest_bronze(self, *, org: str) -> list[tuple[str, str]]:
        """Rebuild the selected repo list from the newest non-empty bronze file."""
        bucket = self._config.storage.bronze_bucket
        keys = [
            obj.object_name
            for obj in self._minio.list_objects(
                bucket, prefix="dataset=repositories/", recursive=True
            )
            if obj.object_name.endswith(".ndjson") and (obj.size or 0) > 0
        ]
        if not keys:
            raise RuntimeError(
                "repositories 304 received but no prior bronze repositories object exists"
            )
        keys.sort(reverse=True)
        reader = BronzeReader(self._minio, bucket=bucket)
        records = reader.read_object_key(keys[0])
        selected: list[tuple[str, str]] = []
        for record in records:
            item = record.get("payload")
            if not isinstance(item, dict):
                continue
            if item.get("archived") is True:
                continue
            name = item.get("name")
            owner_login = ((item.get("owner") or {}) or {}).get("login") or org
            if isinstance(name, str) and name:
                selected.append((str(owner_login), name))
        return selected


def resolve_data_interval(context: dict[str, Any]) -> tuple[datetime, datetime]:
    """Resolve a 24h data interval from the Airflow task context.

    Scheduled/backfill runs with ``CronTriggerTimetable(..., interval=1 day)``
    provide a real window. Manual triggers in Airflow 3 may omit the interval or
    set start==end; in that case use the 24 hours ending at ``run_after`` /
    ``logical_date`` / ``data_interval_end``.
    """
    start = context.get("data_interval_start")
    end = context.get("data_interval_end")
    if (
        isinstance(start, datetime)
        and isinstance(end, datetime)
        and start.tzinfo is not None
        and end.tzinfo is not None
        and end > start
    ):
        return start, end

    anchor = context.get("data_interval_end") or context.get("logical_date")
    dag_run = context.get("dag_run")
    if anchor is None and dag_run is not None:
        anchor = getattr(dag_run, "run_after", None) or getattr(dag_run, "logical_date", None)
    if not isinstance(anchor, datetime):
        raise TypeError("Could not resolve data interval: missing data_interval_* and run_after")
    if anchor.tzinfo is None:
        anchor = anchor.replace(tzinfo=UTC)
    return anchor - DATA_INTERVAL, anchor


def run_extract_from_context(context: dict[str, Any]) -> dict[str, Any]:
    """Airflow task entrypoint: load config, run extract, return XCom metadata."""
    config_path = os.environ.get("PIPELINE_CONFIG_PATH")
    if config_path is None or not config_path.strip():
        raise RuntimeError("PIPELINE_CONFIG_PATH is required")
    config = load_pipeline_config(Path(config_path))

    run_id = context["run_id"]
    data_interval_start, data_interval_end = resolve_data_interval(context)

    extract = BronzeExtract(config)
    try:
        result = extract.run(
            run_id=str(run_id),
            data_interval_start=data_interval_start,
            data_interval_end=data_interval_end,
        )
    finally:
        extract.close()
    return result.to_xcom()
