# 09 - Extract

## Purpose

Specifies the bronze extract task: endpoints, incremental window, per-PR failure handling, and Phase 2 verification.

## Brief requirements covered

- Extract PR metadata, reviews, status checks, associated commits from home-assistant org repos.
- Pagination, rate limits, type hints, error handling, logging, raw JSON (we use NDJSON — divergence).
- ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Extract; divergences: storage, scope)

## Decisions

- Plain Python using `GitHubClient` ([05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md)). No Pandas in this task.
- Always `per_page=100`. Status/check runs for `head.sha`, not merge commit.
- Do not call Get a pull request or Get a commit (list endpoints suffice; saves one call per PR/commit).
- Incremental by `updated_at` within `data_interval_start` inclusive / `data_interval_end` exclusive.
- Non-retryable 4xx on a child endpoint → `extraction_errors` bronze line + continue; 5xx / exhausted rate-limit waits fail the task.
- Backfill uses Airflow's own backfill command ([12_ORCHESTRATION.md](12_ORCHESTRATION.md)); no separate code path.
- Skip forks (`type=sources`) and archived repos (client-side filter; no server-side archived filter).

## Specification

### Runtime

- Plain Python using the shared `GitHubClient`. No Pandas.
- Writes bronze per [07_STORAGE.md](07_STORAGE.md).
- Logging per [04_OBSERVABILITY.md](04_OBSERVABILITY.md).

### Datasets and endpoints

Always pass `per_page=100` (documented maximum; default is 30):

- `repositories` - `GET /orgs/home-assistant/repos?type=sources&per_page=100` (`type=sources` excludes forks server-side; there is no server-side archived filter)
- `pull_requests` - `GET /repos/{owner}/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100`
- `reviews` - `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews?per_page=100` (chronological order)
- `pull_request_commits` - `GET /repos/{owner}/{repo}/pulls/{pull_number}/commits?per_page=100` (the endpoint returns at most 250 commits)
- `commit_statuses` - `GET /repos/{owner}/{repo}/commits/{head_sha}/status?per_page=100` (legacy combined status)
- `check_runs` - `GET /repos/{owner}/{repo}/commits/{head_sha}/check-runs?filter=latest&per_page=100` (GitHub Actions and other apps; `latest` returns only the most recent run per check name, which is what we want after reruns)
- `branch_required_checks` - once per distinct `(owner, repo, base.ref)` in the run: `GET /repos/{owner}/{repo}/rules/branches/{base_ref}` plus `GET /repos/{owner}/{repo}/branches/{base_ref}` (classic `protection` object). Payload stores both responses untouched. Non-retryable 4xx quarantines every PR that used that base ref.

Both status endpoints are required: the combined status endpoint does not return check runs, and Home Assistant uses GitHub Actions. Admin-only `.../branches/{branch}/protection` endpoints are not used (403 without Administration permission).

Status and check runs are fetched for the PR's `head.sha`, not the merge commit.

We do not call `GET /repos/{owner}/{repo}/pulls/{pull_number}` (Get a pull request) or `GET /repos/{owner}/{repo}/commits/{ref}` (Get a commit). The list endpoints already return everything the brief asks for (`merged_at`, `user`, `base.ref`, `head.ref`, commit authors), and these two would add one call per PR or per commit. Their extra fields (`merged`, `merged_by`, `commits`, `additions`, commit `stats` and `files`) are not needed.

### Incremental extraction

- Each run fetches closed PRs whose `updated_at` falls inside the run's data interval (`data_interval_start` inclusive, `data_interval_end` exclusive; with the explicit timetable in [12_ORCHESTRATION.md](12_ORCHESTRATION.md) this is the 24 hours before the trigger).
- Page through the PR list (sorted by `updated_at` desc) and stop once results are older than the interval start.
- Skip archived repositories after listing.

### Failures on a single PR

- A non-retryable 4xx (404, 409, 422) from a child endpoint is written to bronze as an `extraction_errors` line (url, status, PR key) and counted in the run log.
- The run continues and the PR is routed to quarantine as incomplete in transform.
- 5xx responses and exhausted rate-limit waits fail the task.

### API call budget

- Each merged PR costs at least four calls (reviews, commits, status, check runs), more with pagination.
- Log the call count and remaining rate-limit budget per run so the cost of the incremental window is visible.

### Backfill

- Use Airflow's own `airflow backfill create` (CLI or UI) over a configurable window (default 7 days, `pipeline.default_backfill_days`). No separate backfill code path; a backfilled run receives its own data interval and runs the same tasks. Details: [12_ORCHESTRATION.md](12_ORCHESTRATION.md).

## Out of scope

- Transform / compliance ([10_TRANSFORM.md](10_TRANSFORM.md)).
- Concurrent API calls and general retry (bonus: [14_BONUS.md](14_BONUS.md)).

## Verification (Phase 2)

- Manual DAG run and a `--dry-run` backfill, then a 1-day backfill.
- Logged data interval is 24 hours wide (not zero).
- Record API call counts and rate limit usage in `docs/evidence/`.
- Bronze objects appear under the expected partition paths with NDJSON envelopes.

## Open questions

- Confirm skip of archived repos after Phase 0 org listing sample.
- Default backfill window is 7 days, set by `pipeline.default_backfill_days` in `pipeline.yaml` ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md)).
