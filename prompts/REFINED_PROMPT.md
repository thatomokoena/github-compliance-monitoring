# GitHub PR Compliance Monitoring - Build Prompt

> **Superseded.** The single source of truth is now the numbered specs under [`specs/`](../specs/). Start at [`specs/00_OVERVIEW.md`](../specs/00_OVERVIEW.md) and follow the files in order. This prompt is kept unchanged below as the historical record for `AI_USAGE.md`.

## Context

We are building the take-home assignment described in [BRIEF.md](../BRIEF.md): an Airflow-orchestrated pipeline that pulls pull request data from the public `home-assistant` GitHub organisation, determines whether each merged PR met code review and status check standards, and publishes the results to PostgreSQL.

Read `BRIEF.md` in full before starting. Where this prompt and the brief differ, this prompt reflects deliberate decisions; call out anything that looks like it contradicts the brief rather than silently picking one.

I will be questioned on every line of this code in a follow-up call. Prefer simple, explainable solutions over clever or exhaustive ones, and flag over-engineering instead of adding it.

## Working agreement

- Work in the phases below. At the end of each phase, stop and give me a short summary: what was built, how it was verified, the evidence file path, and anything you corrected along the way (hallucinated GitHub fields, Airflow 2 APIs, etc.) so I can record it in `AI_USAGE.md`.
- Phase 0 is a hard gate: do not lock the bronze storage format or write data contracts until I have reviewed the sample pull.
- The "GitHub API reference" section below was taken from the official GitHub REST API docs (version `2026-03-10`). Treat it as the starting point for the contracts, but verify every field against the real payloads captured in Phase 0 and record each discrepancy (documented as required but null or missing, undocumented fields, unexpected enum values). Do not rely on memory for field names.
- Verify every Airflow API, CLI command and config key against the Airflow **3.3.0** documentation listed in the "Airflow 3.3.0 reference" section, not from memory. No Airflow 2 imports or parameters (`schedule_interval`, `airflow.operators.python`, `days_ago`, `execution_date`, etc.).
- The brief is the specification. [Divergences from the brief](#divergences-from-the-brief) lists every place we deliberately differ. If you find a new difference while building, add it to that list (and to `README.md` / `APPROACH.md` later) instead of silently choosing.
- Do not commit, push or open PRs unless I explicitly ask.
- Log every verification run (DAG runs, test runs, `make` targets) into `docs/evidence/`.
- Do not write `AI_USAGE.md`; I will write it.

## Tech stack

- **Orchestration:** Apache Airflow 3.3.0 on the official `apache/airflow:3.3.0` image, extended with a custom Dockerfile. Dags use the Task SDK (`from airflow.sdk import dag, task`). See "Airflow 3.3.0 reference" for the compose layout, schedule, callbacks and backfills.
- **Processing:** Python + Pandas. Use `deltalake` (delta-rs) for Delta tables and `pyarrow` for Parquet. No PySpark, no JVM.
- **Object storage:** MinIO, with `bronze` and `silver` buckets created on startup.
- **Gold:** a dedicated PostgreSQL container, separate from the Airflow metadata database.
- **Data contracts:** [datacontract CLI](https://cli.datacontract.com/) with ODCS contracts.
- **Containers:** Docker + docker-compose. Airflow UI at http://localhost:8080.
- **Task runner:** Make.

## Architecture

```mermaid
flowchart LR
  GitHubAPI[GitHub REST API] -->|extract| Bronze["MinIO bronze: NDJSON"]
  Bronze -->|transform| Silver["MinIO silver: Delta tables"]
  Silver -->|load| Gold["Postgres gold"]
```

One DAG, `github_compliance`, scheduled daily at 12:00 AM (midnight UTC), with three tasks: `extract >> transform >> load`. The schedule is an explicit `CronTriggerTimetable("0 0 * * *", timezone="UTC", interval=timedelta(days=1))`, not a bare cron string (see "Airflow 3.3.0 reference" for why).

### Extract (bronze)

- Plain Python using the shared `GitHubClient` (see below). No Pandas in this task.
- Store API responses in the bronze bucket as **NDJSON** (`.ndjson`, one JSON object per line), **with no changes to the API payload**. Write one file per dataset per run per partition (not one file per PR or per API response), appending lines as pages arrive so memory stays flat. This keeps the file count low and reads fast.
- **Bronze line shape (working default, confirm after Phase 0):** each line is an envelope that carries metadata next to the untouched payload:

  ```json
  {
    "run_id": "scheduled__2026-12-03T00:00:00+00:00",
    "extracted_at": "2026-12-03T00:01:12.345678+00:00",
    "owner": "home-assistant",
    "repo": "core",
    "pr_number": 12345,
    "head_sha": "…",
    "payload": { "…": "API object exactly as returned" }
  }
  ```

  - Endpoints that return a JSON array (repositories, pull requests, reviews, PR commits): one line per array element.
  - Endpoints that return a wrapper object (combined status, check runs): one line per response page, with the wrapper stored untouched in `payload`. This keeps `total_count`, and a commit with zero check runs still produces a line, so "fetched and empty" is distinguishable from "never fetched".
  - The parent keys (`owner`, `repo`, `pr_number`, `head_sha`) are there because child objects do not reliably link back to their PR (PR commits have no PR reference; the `pull_requests` array on a check run is empty for forks). Which parent keys each dataset needs is decided from the Phase 0 payloads. Do not parse the `*_url` fields to recover them; GitHub explicitly advises against it.
  - `payload` is never modified, renamed or filtered.
- Datasets and endpoints (always pass `per_page=100`, the documented maximum; the default is 30):
  - `repositories` - `GET /orgs/home-assistant/repos?type=sources&per_page=100` (`type=sources` excludes forks server-side; there is no server-side archived filter)
  - `pull_requests` - `GET /repos/{owner}/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100`
  - `reviews` - `GET /repos/{owner}/{repo}/pulls/{pull_number}/reviews?per_page=100` (chronological order)
  - `pull_request_commits` - `GET /repos/{owner}/{repo}/pulls/{pull_number}/commits?per_page=100` (the endpoint returns at most 250 commits)
  - `commit_statuses` - `GET /repos/{owner}/{repo}/commits/{head_sha}/status?per_page=100` (legacy combined status)
  - `check_runs` - `GET /repos/{owner}/{repo}/commits/{head_sha}/check-runs?filter=latest&per_page=100` (GitHub Actions and other apps; `latest` returns only the most recent run per check name, which is what we want after reruns)
- Both status endpoints are required: the combined status endpoint does not return check runs, and Home Assistant uses GitHub Actions.
- Status and check runs are fetched for the PR's `head.sha`, not the merge commit.
- We do not call `GET /repos/{owner}/{repo}/pulls/{pull_number}` (Get a pull request) or `GET /repos/{owner}/{repo}/commits/{ref}` (Get a commit). The list endpoints already return everything the brief asks for (`merged_at`, `user`, `base.ref`, `head.ref`, commit authors), and these two would add one call per PR or per commit. Their extra fields (`merged`, `merged_by`, `commits`, `additions`, commit `stats` and `files`) are not needed.
- **Failures on a single PR:** a non-retryable 4xx (404, 409, 422) from a child endpoint is written to bronze as an `extraction_errors` line (url, status, PR key) and counted in the run log. The run continues and the PR is routed to quarantine as incomplete. 5xx responses and exhausted rate-limit waits fail the task.
- **Incremental extraction:** each run fetches closed PRs whose `updated_at` falls inside the run's data interval (`data_interval_start` inclusive, `data_interval_end` exclusive; with the explicit timetable above this is the 24 hours before the trigger). Page through the PR list (sorted by `updated_at` desc) and stop once results are older than the interval start.
- **Backfill:** use Airflow's own `airflow backfill create` (CLI or UI) over a configurable window (default 30 days). No separate backfill code path; a backfilled run receives its own data interval and runs the same tasks.

### Transform (silver)

- Read bronze through a single `BronzeReader` class that reads each `.ndjson` object from MinIO (`pd.read_json(..., lines=True)` or `pyarrow.json`) and adds the `file_location` audit column. Pandas has no equivalent of PySpark's `input_file_name()`, so the reader sets it explicitly per file (`s3://bronze/<object key>`). No other code reads bronze.
- Validate bronze data against the data contracts; route records that fail to a `quarantine` dataset with the failure reason.
- Flatten into silver Delta tables: `pull_requests`, `reviews`, `pull_request_commits`, `commit_statuses`, `check_runs`.
- Compute `pr_compliance` (merged PRs only, `merged_at` not null) and write it to silver as a Delta table.
- Writes are idempotent: Delta MERGE on natural keys so rerunning a day does not duplicate rows.
- The brief asks for the transform input to be predefined with `json-schema` "to determine field types". The ODCS contracts are the single source of truth; generate JSON Schema from them with `datacontract export --format jsonschema`, commit the output under `contracts/jsonschema/`, and have the transform load those schema files at runtime to validate records and set the Pandas dtypes when reading the NDJSON. Generating the files without using them would not meet the brief.
- The transform's completion log event includes the brief's summary statistics for the PRs it processed: total PRs, compliant PRs, compliance rate, and violations by repository. The cumulative, queryable versions are the gold views.

### Load (gold)

- Upsert `pr_compliance` from silver into Postgres `gold.pr_compliance`, keyed on `(organization, repository, pr_number)`.
- The schema is created by init scripts in `sql/init/` when the Postgres container starts.
- Summary statistics are SQL views:
  - `gold.compliance_summary` - total PRs, compliant PRs, compliance rate
  - `gold.violations_by_repository` - non-compliant PR count per repository, split by failure type

### Output table: `pr_compliance`

Columns required by the brief, plus keys and audit columns:

- `organization`, `repository`, `pr_number`, `pr_title`, `author`, `merged_at`
- `code_review_passed` (boolean)
- `status_checks_passed` (boolean)
- `is_compliant` (boolean, both of the above)
- `is_bot_author` (boolean)
- `approved_review_count`, `commit_count` (integers)
- Audit columns (see below)

## Audit columns

Every silver table, the quarantine dataset and `gold.pr_compliance` carry:

- `run_id` - Airflow run ID of the extraction that produced the source record (from the bronze envelope).
- `extracted_at` - UTC timestamp when the record was fetched from the API (from the bronze envelope).
- `file_location` - full `s3://bronze/...` path of the NDJSON file the record was read from (added by `BronzeReader`, never stored in bronze).

Silver and gold additionally carry `processed_at` / `loaded_at` (UTC), set by the transform and load tasks. A single `add_audit_columns` helper in `shared/` applies them, so the column names and types are defined in one place. Audit columns are part of the data contracts.

## Airflow 3.3.0 reference

Taken from the Airflow 3.3.0 documentation. Re-read the pages before writing code.

Documentation consulted:
- [Airflow 3.3.0 release blog](https://airflow.apache.org/blog/airflow-3.3.0/)
- [Running Airflow in Docker](https://airflow.apache.org/docs/apache-airflow/3.3.0/howto/docker-compose/index.html) and the official [`docker-compose.yaml`](https://airflow.apache.org/docs/apache-airflow/3.3.0/docker-compose.yaml)
- [Dags](https://airflow.apache.org/docs/apache-airflow/3.3.0/core-concepts/dags.html), [Timetables](https://airflow.apache.org/docs/apache-airflow/3.3.0/authoring-and-scheduling/timetable.html), [Cron and time intervals](https://airflow.apache.org/docs/apache-airflow/3.3.0/authoring-and-scheduling/cron.html)
- [Backfill](https://airflow.apache.org/docs/apache-airflow/3.3.0/core-concepts/backfill.html)
- [Callbacks](https://airflow.apache.org/docs/apache-airflow/3.3.0/administration-and-deployment/logging-monitoring/callbacks.html)

### Authoring rules

- Import from the Task SDK: `from airflow.sdk import dag, task` (and `DAG` if using the context manager). Anything under `airflow.operators.*`, `airflow.decorators` or `airflow.utils.dates` is Airflow 2 style. Standard operators, if needed at all, come from `airflow.providers.standard`.
- Timetable classes come from `airflow.timetables.trigger` (e.g. `CronTriggerTimetable`).
- Define the Dag with the `@dag` decorator and call the decorated function at module top level; Airflow only loads Dags found at the top level of a Dag file.
- Set `catchup=False` explicitly (history is loaded with backfills) and `max_active_runs=1`, so runs do not compete for the GitHub rate limit or write the same Delta tables at the same time.
- Keep module-level code in Dag files cheap. Do not read Variables, Connections or call APIs at import time.
- Pass only small metadata between tasks through XCom (object-store paths, counts, run identifiers), never DataFrames or record lists. Data moves through MinIO.
- The configuration is read from `config/pipeline.yaml` and environment variables inside the tasks, with no fallbacks for required values.
- Use the run context (`data_interval_start`, `data_interval_end`, `run_id`, `dag_run.run_type`) from the Task SDK context rather than `datetime.now()`, so reruns and backfills are deterministic.
- Features new in 3.3.0 that we deliberately do **not** use: the task and asset state store, the Java/Go Task SDK, asset partition mappers, pluggable retry policies and `@result`. An extract that is retried reruns its window from scratch and overwrites its own bronze file, so checkpoint state adds nothing.

### Schedule and data interval

- In Airflow 3, a bare cron string such as `schedule="0 0 * * *"` resolves to `CronTriggerTimetable`, which has **no data interval**: `data_interval_start` equals `data_interval_end`, both being the trigger time. Our incremental extraction needs a real window, so the Dag must use an explicit `CronTriggerTimetable("0 0 * * *", timezone="UTC", interval=timedelta(days=1))`. Each run then covers the 24 hours before the 12:00 AM trigger. Do not use `CronDataIntervalTimetable` (it anchors `logical_date` to the start of the interval and behaves differently when a Dag is paused and resumed).
- The `run_id` and `logical_date` of a trigger-timetable run are the trigger time.
- Add a unit test for the Dag that asserts the timetable class, cron expression, timezone and interval.

### Docker setup

The official 3.3.0 quick-start compose file defines: `postgres` (metadata), `redis`, `airflow-apiserver` (port 8080, health at `/api/v2/monitor/health`), `airflow-scheduler`, `airflow-dag-processor`, `airflow-worker` (Celery), `airflow-triggerer`, `airflow-init` and optional `flower`. Our compose file starts from it with these changes:

- **Executor:** `LocalExecutor`, so no `redis`, Celery worker or flower is needed. Keep `airflow-apiserver`, `airflow-scheduler`, `airflow-dag-processor` and `airflow-init`; the Dag processor is a separate required service in Airflow 3. Drop `airflow-triggerer` unless a deferrable operator is used (none is planned). Verify in the 3.3.0 executor docs that this combination is supported, and record it as a divergence from the official quick-start.
- **Image:** `build: .` with a `Dockerfile` that starts `FROM apache/airflow:3.3.0` and installs project requirements with `pip install "apache-airflow==${AIRFLOW_VERSION}" -r requirements.txt` (pinning Airflow so pip cannot upgrade or downgrade it). Consider the 3.3.0 constraints file (`constraints-3.3.0` branch in the Airflow repo). Check the Python version in the image and confirm `deltalake`, `pyarrow` and `pandas` have compatible wheels. Do not use `_PIP_ADDITIONAL_REQUIREMENTS` (it installs on every start).
- **Metadata database:** its own `postgres` service, separate from the gold Postgres container.
- **Secrets and defaults:** the official file contains fallbacks such as `${AIRFLOW__API_AUTH__JWT_SECRET:-airflow_jwt_secret}`, a `FERNET_KEY` placeholder and the `airflow`/`airflow` login. Do not copy fallbacks: take the Fernet key, JWT secret and admin credentials from `.env` (with a committed `.env.example`) and fail if they are missing.
- **Examples off:** `AIRFLOW__CORE__LOAD_EXAMPLES: 'false'`.
- **Auth manager:** the official file configures `FabAuthManager`. Check the 3.3.0 docs and the image for which auth manager is the simplest working option that gives a login at http://localhost:8080, and state the choice.
- **Mounts:** `airflow/dags`, `logs`, `config`, `plugins`, and the `src/` package on the Python path (installed into the image or mounted and added to `PYTHONPATH`, one approach only).
- **Linux:** set `AIRFLOW_UID` in `.env` so mounted files are not owned by root.
- **Startup order:** `airflow-init` runs the database migration and creates the admin user and must complete before the other Airflow services start. MinIO bucket creation and gold Postgres initialisation must also finish before the first run.
- Health checks on every service so `make up` can wait until the stack is ready.

### Backfills

- Command (CLI, run inside an Airflow container): `airflow backfill create --dag-id github_compliance --from-date <date> --to-date <date> --reprocess-behavior <none|failed|completed> --max-active-runs 1`. Optional flags: `--run-backwards`, `--dry-run`, `--dag-run-conf`. The same is available from the UI (Trigger, then Backfill).
- Reprocess behaviour: `none` skips logical dates that already have a run, `failed` reruns only failed ones, `completed` reruns completed and failed ones. The Makefile target defaults to `failed`; document how to force a full reprocess with `completed`.
- Backfill `max_active_runs` is separate from the Dag's `max_active_runs`; set both to 1 for this project.
- In 3.3.0 backfilled runs use the latest Dag bundle version by default, while cleared or rerun runs use the original version unless `run_on_latest_version` or `rerun_with_latest_version` says otherwise. Document this in the README, because it matters when code changes between runs.
- Run a `--dry-run` first in the verification step to record which dates would be created.

### Callbacks

- Task and Dag callbacks (`on_failure_callback`, `on_success_callback`, `on_retry_callback`, `on_execute_callback`, `on_skipped_callback`) accept a function or a list of functions and receive a context mapping (for example `run_id`, `task_instance_key_str`). Details and caveats for our alerting are in the Alerting section.

## GitHub API reference (API version 2026-03-10)

Summarised from the official docs. Use it to draft the data contracts, then reconcile with the Phase 0 payloads.

Documentation consulted:
- [Pull requests](https://docs.github.com/en/rest/pulls/pulls?apiVersion=2026-03-10) (List, Get, List commits on a pull request)
- [Commits](https://docs.github.com/en/rest/commits/commits?apiVersion=2026-03-10) (Get a commit)
- [Pull request reviews](https://docs.github.com/en/rest/pulls/reviews?apiVersion=2026-03-10)
- [Check runs](https://docs.github.com/en/rest/checks/runs?apiVersion=2026-03-10) (List check runs for a Git reference)
- [Commit statuses](https://docs.github.com/en/rest/commits/statuses?apiVersion=2026-03-10) (Get the combined status)
- [Repositories](https://docs.github.com/en/rest/repos/repos?apiVersion=2026-03-10) (List organization repositories)
- [Rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api?apiVersion=2026-03-10), [pagination](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api?apiVersion=2026-03-10), [best practices](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api?apiVersion=2026-03-10), [API versions](https://docs.github.com/en/rest/about-the-rest-api/api-versions?apiVersion=2026-03-10)

### Fields we use, per dataset

**`repositories`** (list item is a `Minimal Repository`): `id`, `name`, `full_name`, `owner.login`, `fork`, `archived`, `disabled`, `private`, `default_branch`, `pushed_at`, `updated_at`.

**`pull_requests`** (list item is a `Pull Request Simple`, not the full pull request):
- `id`, `number`, `state`, `title`, `created_at`, `updated_at`, `closed_at` (nullable), `merged_at` (nullable)
- `user` (nullable: `login`, `id`), `author_association`, `draft`
- `base.ref`, `base.sha`, `base.repo.name`, `base.repo.owner.login`; `head.ref`, `head.sha`, `head.repo` (documented as required, but a deleted fork makes it null in practice; check in Phase 0)
- Not present on the list item: `merged`, `merged_by`, `commits`, `additions`, `deletions`, `changed_files`. Merge status is therefore derived from `merged_at IS NOT NULL`. Organisation name comes from `base.repo.owner.login`.

**`reviews`** (`Pull Request Review`): `id`, `user` (nullable: `login`, `id`), `state` (documented only as a string; expected `APPROVED`, `CHANGES_REQUESTED`, `COMMENTED`, `DISMISSED`, `PENDING`, confirm the casing and values in Phase 0), `submitted_at` (optional; absent on pending reviews), `commit_id` (nullable), `author_association`, `is_copilot_code_review` (optional boolean). The list is chronological.

**`pull_request_commits`** (`Commit`): `sha`, `commit.author` and `commit.committer` (nullable `Git User`: `name`, `email`, `date`), `commit.message`, `author` and `committer` (a `Simple User` with `login` and `id`, **or an empty object `{}`, or null** when the commit email is not linked to a GitHub account), `parents[].sha`. `stats` and `files` exist in the schema but are only populated by Get a commit. Commit author information for the brief means both the git identity (`commit.author`) and the GitHub account (`author`) when present.

**`commit_statuses`** (combined status wrapper): `state`, `total_count`, `sha`, `statuses[]` with `id`, `context`, `state` (`error`, `failure`, `pending`, `success`), `description`, `target_url`, `created_at`, `updated_at`, and `required` (boolean or null). The wrapper also embeds a large `repository` object that we do not use. Notes:
- The combined `state` is `pending` when there are no statuses at all, so it cannot tell "no statuses" from "statuses still running". Evaluate `statuses[]` and `total_count` instead.
- `statuses[]` is paginated, so follow `Link` headers.
- Check in Phase 0 whether `statuses[].required` is populated for Home Assistant. If it is, it may remove the need for the "all checks are required" assumption for legacy statuses.

**`check_runs`** (wrapper `{ total_count, check_runs[] }`): per run `id`, `head_sha`, `name`, `status` (`queued`, `in_progress`, `completed`, `waiting`, `requested`, `pending`), `conclusion` (nullable: `success`, `failure`, `neutral`, `cancelled`, `skipped`, `timed_out`, `action_required`), `started_at` (nullable), `completed_at` (nullable), `check_suite.id`, `app` (nullable: `id`, `slug`, `name`), `pull_requests[]` (empty for forks). Notes:
- `conclusion` and `completed_at` are null until the run completes.
- The endpoint looks at a maximum of the 1000 most recent check suites for a ref.
- The brief's "completed timestamp" is `completed_at`.

### Cross-cutting API behaviour

- **Versioning:** requests without `X-GitHub-Api-Version` default to `2022-11-28`. We pin `2026-03-10` in config and send it on every request. GitHub only adds fields within a version (additive changes), so contracts must allow unknown extra fields.
- **Pagination:** use the `Link` header; each paginated endpoint uses `page`, `before`/`after` or `since`, so never build page numbers yourself. `per_page` above the maximum is silently clamped to 100 with no error. Wrapper endpoints (`check_runs`, combined status) paginate the array inside the object.
- **Rate limits:**
  - Authenticated limit is 5,000 requests per hour. Headers are `x-ratelimit-limit`, `x-ratelimit-remaining`, `x-ratelimit-used`, `x-ratelimit-reset` (UTC epoch seconds) and `x-ratelimit-resource`. Header values can vary slightly between responses, so use them for pacing, not exact accounting.
  - A primary or secondary limit returns 403 or 429. If `retry-after` is present, wait that many seconds. Otherwise, if `x-ratelimit-remaining` is `0`, wait until `x-ratelimit-reset`. Otherwise wait at least one minute, then back off exponentially, and give up with an error after a fixed number of retries.
  - Secondary limits: at most 100 concurrent requests. GitHub's best practice is to prefer serial requests, so the bonus concurrency must use a small bounded pool.
- **Conditional requests:** most endpoints return `etag`; a `304 Not Modified` for an authorised request does not count against the primary limit. Sorting by `updated` reorders pages, so ETags on paged PR lists are unreliable. Treat this as a bonus optimisation only.
- **Redirects:** follow 301/302/307 responses; a 404 can also mean "no access" for some resources.
- **API call budget:** each merged PR costs at least four calls (reviews, commits, status, check runs), more with pagination. Log the call count and remaining budget per run so the cost of the incremental window is visible.

### Contract guidelines

- One ODCS contract per bronze envelope dataset and per silver table. Contracts describe the fields in "Fields we use" plus the envelope and audit columns, and allow additional properties.
- Mark nullability exactly as documented, plus the cases found in Phase 0 (`head.repo`, `{}` for commit `author`/`committer`, null `user`).
- Enumerations (`conclusion`, `status`, review `state`, commit status `state`) are validated against the documented values; an unexpected value goes to quarantine rather than being coerced.
- Record every difference between the docs and the real payloads in `docs/evidence/sample_pull/DISCREPANCIES.md` and reference it from `APPROACH.md`.

## Compliance rules

- **Code review passed:**
  - Use reviews with a non-null `user`, a `submitted_at`, and a state other than `PENDING`.
  - Order each reviewer's reviews by `submitted_at`, then `id`, and keep their latest review, ignoring `COMMENTED`. Exclude the PR author (compare `user.id`).
  - Passed if at least one of those latest reviews is `APPROVED`. A later `CHANGES_REQUESTED` or `DISMISSED` from the same reviewer overrides their earlier approval.
  - Also store `approved_review_count` (the raw number of `APPROVED` reviews, as the brief asks); the compliance decision does not use it.
- **Status checks passed:**
  - Every check run (latest per name) must have `status = completed` and `conclusion` in `success`, `skipped` or `neutral`.
  - Every legacy commit status must have `state = success`.
  - A PR with zero check runs and zero statuses **fails**.
- **Compliant:** both of the above are true.
- Also store `commit_count` (number of commits returned for the PR). The endpoint caps at 250, so PRs that hit the cap log a warning.

## Storage layout

- Partitioning: `dataset=<name>/year=YYYY/month=MM/day=DD`, with month and day zero-padded (`month=03`, `day=07`). Partition columns are strings so the padding is preserved.
- Bronze partitions use the date of the run's `data_interval_start` (the day the data covers, not the day the task ran; the actual fetch time is in `extracted_at`). File name: `<run_id>.ndjson` (sanitised for object keys), e.g. `dataset=pull_requests/year=2026/month=12/day=03/<run_id>.ndjson`. Rerunning the same run overwrites its own file, so reruns do not duplicate data.
- Silver partitions use the PR's `closed_at` date (equal to the merge date for merged PRs). Child tables (reviews, commits, statuses, check runs) use their parent PR's `closed_at`.

## Shared GitHub API client

A `GitHubClient` class in `src/github_compliance/shared/api/`, used for every GitHub request:

- **Interceptor:** shared headers (`Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2026-03-10`, `User-Agent`) are defined in one place and applied to every request. Individual calls can add or override headers for that request only. The API version comes from config, not a code literal scattered around.
- **Pagination:** follow the `Link` header (`rel="next"`) rather than computing page numbers; must handle result sets larger than 10,000. For wrapper responses (`check_runs`, combined status), paginate over the array inside the object.
- **Rate limits:** read the `x-ratelimit-*` headers (header names are case-insensitive). When the budget is exhausted wait until `x-ratelimit-reset`. On 403/429 follow the documented order: `retry-after` if present, else `x-ratelimit-reset` if remaining is `0`, else at least 60 seconds with exponentially increasing waits and a fixed maximum number of retries, then raise. Following the rate-limit instructions is core behaviour; general retry/backoff for other transient errors is the bonus.
- **Redirects:** follow them.
- **Errors:** typed exceptions; log every failed request with method, URL, status and remaining rate limit.
- The token comes from `GITHUB_TOKEN` (a fine-grained PAT with public read-only access). It is required; fail fast at startup if it is missing.

## Coding standards

- Object-oriented, typed Python (`mypy --strict` must pass).
- Fail fast on missing or invalid configuration. No fallback defaults for values we expect to exist.
- Pre-commit hooks:
  - `ruff` (format + lint) for Python
  - `yamllint` for YAML
  - `mypy --strict`
  - `datacontract lint` for every contract in `contracts/`
- Unit tests with pytest for the compliance rules, the API client (pagination, rate limit handling, header merging), and contract validation. A DAG import/structure test under `tests/airflow/`.

## Logging

All application logs are single-line JSON with this shape:

```json
{
  "ts": "2026-12-03T15:40:12.345678+00:00",
  "level": "INFO",
  "logger": "github_compliance.bronze.extract",
  "message": "SUCCESS job_id=… repos=12 prs=184 api_calls=752 rejected=0",
  "event": "extract.completed",
  "job_id": "…",
  "pipeline": "github_compliance",
  "trigger": "scheduled"
}
```

- `logger` is the Python module name.
- `event` follows `<task>.<action>` (e.g. `extract.started`, `transform.quarantined`, `load.completed`).
- `job_id` is the Airflow run ID.
- `trigger` comes from the Dag run's `run_type` (for example scheduled, manual, backfill). Confirm the exact enum values in the 3.3.0 docs and map them in one place.
- Airflow's own task logs wrap our lines, so the UI shows our JSON as the message body. Our JSON lines must still be valid on their own.

## Alerting

- An Airflow `on_failure_callback` (set once through `default_args`) emits a structured log event with `level=ERROR` and `event=alert.task_failed`, including DAG, task, run ID and exception.
- Airflow 3.3.0 only runs callbacks when a worker-driven state change happens (not when someone changes state from the UI or CLI), and callback errors and output appear in the Dag processor logs under `$AIRFLOW_HOME/logs/dag_processor/...`, not in the task log. Document this in the README alerting section and make sure the Dag processor logs are visible in the compose setup.
- A Slack-compatible webhook is controlled by an explicit config flag (`alerting.webhook.enabled` in `config/pipeline.yaml`). When enabled, `ALERT_WEBHOOK_URL` is required and the pipeline fails fast if it is missing.

## Makefile targets

`up` (build, start, wait until healthy), `down` (stop; a separate `clean` target also removes volumes), `logs`, `test`, `lint`, `backfill FROM=<date> TO=<date>` (wraps `airflow backfill create`; with `DRY_RUN=1` it only prints the dates), `trigger` (manual run), `samples` (export sample `.json` and `.parquet` into `samples/`), `psql` (open a shell on the gold database).

## Folder structure

```
github-compliance-monitoring/
├── src/github_compliance/
│   ├── bronze/extract.py
│   ├── silver/transform.py
│   ├── gold/load.py
│   ├── domain/              Compliance rules and typed models
│   └── shared/
│       ├── api/             GitHubClient: interceptor, pagination, rate limits
│       ├── alerting/        Failure callback and webhook sender
│       ├── data_contract/   Contract loading and validation
│       ├── audit/           add_audit_columns helper (run_id, extracted_at, file_location)
│       ├── logging/         JSON log formatter
│       ├── storage/         MinIO, NDJSON writer, BronzeReader, Delta helpers
│       └── config.py        Typed config loaded from config/pipeline.yaml + env
├── airflow/dags/github_compliance.py
├── contracts/               One ODCS contract per dataset, plus generated jsonschema/
├── config/pipeline.yaml
├── sql/init/                Gold schema and summary views
├── tests/
│   ├── unit/
│   └── airflow/
├── samples/                 Exported .json and .parquet for submission
├── docs/evidence/           Run logs and the Phase 0 sample pull
├── prompts/                 Prompts used to direct the AI agent (referenced from AI_USAGE.md)
├── Dockerfile
├── docker-compose.yml
├── Makefile
├── pyproject.toml
├── .pre-commit-config.yaml
├── .env.example
├── AGENTS.md                Context file for AI tools (the brief asks to include it)
├── AI_USAGE.md              Written by me, not by the agent
├── APPROACH.md              The brief's "brief document explaining your approach"
└── README.md
```

## Phases

### Phase 0 - Sample pull (hard gate)

1. Build the minimal `GitHubClient` (interceptor, pagination, rate limit reading).
2. Write a throwaway script that pulls 2-3 merged PRs from `home-assistant/core` across every endpoint listed under Extract.
3. Save each response **unmodified** to `docs/evidence/sample_pull/<dataset>/`, together with the response headers (`Link`, `X-RateLimit-*`) in a separate file.
4. Also write a draft NDJSON bronze file per dataset in the working envelope shape (see Extract) next to the raw responses, so I can compare them side by side. List which parent keys each dataset needs and why.
5. Compare the real payloads with the "GitHub API reference" section and write `docs/evidence/sample_pull/DISCREPANCIES.md`. Cover: nullable or missing fields, undocumented fields, review `state` values and casing, whether `statuses[].required` is populated, and the pagination headers actually returned. Include at least one PR that has a fork head, one with a bot author, and one with more than 30 check runs so pagination is exercised. Check whether the official OpenAPI description (`github/rest-api-description`) has a `2026-03-10` file, and if it does, say whether it should be used to generate or validate the contracts.
6. **Stop.** I will review the payloads, the discrepancies and the draft envelopes before we lock the bronze format and write the contracts.

### Phase 1 - Environment

docker-compose with Airflow 3.3.0 (as described in "Docker setup"), MinIO (with bucket creation), and gold Postgres; Dockerfile; Makefile; `pyproject.toml`; pre-commit; `AGENTS.md` with the conventions in this prompt. Include a trivial `github_compliance` Dag skeleton with the real timetable and three placeholder tasks. Verify: `make up`, the Airflow UI loads at http://localhost:8080, all services report healthy, the Dag appears without import errors and shows the expected schedule, MinIO buckets exist, `make psql` connects.

### Phase 2 - Extract

Full extract task writing to bronze with incremental windowing. Verify with a manual DAG run, a `--dry-run` backfill, and a 1-day backfill; check that the logged data interval is 24 hours wide (not zero); record API call counts and rate limit usage.

### Phase 3 - Contracts and transform

ODCS contracts for every bronze and silver dataset (drafted from the "GitHub API reference" section and reconciled against the Phase 0 payloads, following the contract guidelines), generated JSON Schema, silver Delta tables, quarantine, and `pr_compliance`. Verify idempotency by running the same day twice.

### Phase 4 - Load

Gold schema, views, and upsert. Verify row counts match between silver and Postgres and query the summary views.

### Phase 5 - Documentation and samples

`README.md` (setup, architecture, logging format, alerting, how to run backfills), `APPROACH.md`, and `make samples` output committed to `samples/`.

### Phase 6 - Bonus (only after Phases 0-5 work end to end)

- Concurrent API calls, using a small bounded pool (GitHub recommends serial requests and caps concurrency at 100), with the rate-limit logic shared across workers.
- Retry with exponential backoff for transient errors (5xx, connection errors).
- Conditional requests (`ETag` / `If-None-Match`) for stable endpoints such as the repository list.

## Assumptions (confirm or change)

- Required status checks cannot be read without admin rights on the repo, so all check runs and statuses on `head.sha` are treated as required.
- PRs with zero checks fail the status check rule. The combined status `state` is not used because it reads `pending` when a commit has no statuses.
- Commit count is the number of commits the PR commits endpoint returns; it is capped at 250 and no extra call is made for larger PRs.
- A non-retryable 4xx on a single PR's child endpoint quarantines that PR as incomplete instead of failing the whole run.
- Closed-but-not-merged PRs are extracted to bronze and silver but excluded from `pr_compliance`.
- Archived repositories and forks are skipped.
- Bot-authored PRs (dependabot, renovate, etc.) are included and marked with `is_bot_author`.
- Silver is partitioned by the PR's `closed_at` date; bronze by the run's `data_interval_start` date.
- Default backfill window is 30 days.
- "12:00 AM" in the brief has no timezone, so it is read as midnight UTC.
- Merge status is derived from `merged_at IS NOT NULL` (the list endpoint has no `merged` field).

## Divergences from the brief

Every row below is a deliberate difference from [BRIEF.md](../BRIEF.md) or a stricter reading of it. Each must be repeated in `README.md` and `APPROACH.md` with the reason, and recorded in `docs/evidence/` when the implementation confirms or changes it.

- **Storage.**
  - Brief: "Storage: Local files (JSON/Parquet)"; extract "Save raw data to local JSON files" and "Save processed data to `.parquet` files".
  - We: raw data goes to a MinIO `bronze` bucket as NDJSON; processed data goes to a MinIO `silver` bucket as Delta tables (Parquet files plus a transaction log).
  - Why: the Medallion architecture with MinIO was chosen as the project's storage design.
  - Mitigation: `make samples` exports real `.json` and `.parquet` files into `samples/`, and the MinIO volume is bind-mounted so files are visible on disk.
- **Raw file format.** The brief says JSON files; bronze uses NDJSON (`.ndjson`), one object per line in an envelope with `run_id` and `extracted_at`. Reason: far fewer files and faster reads. The API payload inside the envelope is unchanged.
- **Where processed Parquet is produced.** The brief puts processed `.parquet` output in the extract task; here it is produced by the transform task (silver). Extract only writes bronze.
- **Code review rule.**
  - Brief: "at least one approved review".
  - We: at least one reviewer whose latest non-`COMMENTED` review is `APPROVED`, excluding the PR author. A later `CHANGES_REQUESTED` or `DISMISSED` cancels an approval.
  - Why: a literal count passes PRs whose approval was later dismissed, or self-approved.
  - Also stored: `approved_review_count` (the brief's raw count).
- **Status checks rule.**
  - Brief: "All required checks successful".
  - We: all check runs and commit statuses on `head.sha` must be `success`, `skipped` or `neutral`; a PR with none fails.
  - Why: the list of required checks lives in branch protection, which needs admin rights on the repository.
- **Which PRs are scored.** The brief says "compliance status for each PR". We score merged PRs only (`merged_at` not null). Closed-but-unmerged PRs are kept in bronze and silver. Why: the brief's compliance question is about code that reached the base branch. This is a reading of "closed, confirm merge status" and needs your confirmation.
- **Scope of extraction.**
  - Brief: fetch data from the organisation's repositories, with no time window.
  - We: incremental daily extraction by `updated_at`, plus a configurable backfill window (default 30 days), over non-fork, non-archived repositories.
  - Why: the full history of `home-assistant/core` alone is far larger than the 5,000 requests per hour budget allows (each PR needs at least four calls).
- **Tech stack.**
  - Brief lists "Output: PostgreSQL DB in a container / (optional: in-memory DuckDB)". We use Postgres only.
  - Brief lists "Pandas OR PySpark". We use Pandas, with `deltalake` for Delta tables. Not a divergence, but the choice must be justified in `APPROACH.md`: no JVM, smaller image, and the data volume does not need Spark.
- **Docker setup.** The official Airflow quick-start uses `CeleryExecutor`, Redis, a worker and flower. We use `LocalExecutor` with the apiserver, scheduler, Dag processor and metadata Postgres only. Why: a single-machine pipeline gains nothing from Celery, and fewer containers are easier to explain.
- **Data contracts, MinIO, pre-commit, Make and the Medallion layout** are additions the brief does not mention. They do not change any required behaviour.
- **Summary statistics.** The brief lists them under Transform. They are logged by the transform task and persisted as gold SQL views (the queryable form). Cumulative numbers come from the views.
- **Alerting.** The brief asks for "alerting details". We provide a structured failure log event and an optional webhook; there is no email or on-call integration.

## Brief conformance checklist

Before declaring a phase done, check each brief requirement below and note where it is satisfied. Anything not satisfied must appear in the divergences list.

- **Extract:**
  - PR fields: organisation, repository, number, title, state, `merged_at`, author login and id, `base.ref`, `head.ref`.
  - Reviews: list, state per review, approved review count.
  - Status: combined commit status, and check runs with name, conclusion and completed timestamp.
  - Commits: SHAs, commit count, commit author information.
  - Pagination beyond 10,000 results, rate limit handling via `X-RateLimit-*` headers, type hints, error handling and logging.
- **Transform:**
  - Input schema predefined with JSON Schema and used to determine field types.
  - Output fields exactly as named in the brief: `pr_number`, `pr_title`, `author`, `repository`, `merged_at`, `code_review_passed`, `status_checks_passed`, `is_compliant`.
  - Summary statistics: total PRs, compliance rate, violations by repository.
- **Load:** Postgres container initialised with a structured schema; loading happens in a dedicated Airflow task.
- **Docker:** `docker-compose.yml` with Airflow 3.3.0, all dependencies configured, UI at http://localhost:8080.
- **Dag:** daily at 12:00 AM, tasks `extract >> transform >> load`, proper dependencies, error handling, comprehensive logging.
- **Source code:** clean, documented (docstrings on public classes and functions), typed, unified error handling and logging.
- **Documentation:** environment setup, logging format and alerting details, sample output files (`.json`, `.parquet`), a detailed `README.md`, `APPROACH.md`, the assumptions list, and `AI_USAGE.md` written by me.
- **Bonus (last):** concurrent API calls and retry with exponential backoff.
