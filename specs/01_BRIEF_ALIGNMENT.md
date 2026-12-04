# 01 - Brief alignment

## Purpose

Records every deliberate difference from [BRIEF.md](../BRIEF.md), the assumptions that need confirmation, and a conformance checklist. If a new difference appears while building, add it here instead of silently choosing.

Satisfied by / referenced from: every later spec. Divergences must also appear in `README.md` and `APPROACH.md` ([13_DOCUMENTATION.md](13_DOCUMENTATION.md)).

## Assumptions (confirm or change)

- Required status checks are read with pull access via rulesets (`GET .../rules/branches/{branch}`) and classic protection on `GET .../branches/{branch}`. Admin-only `.../protection` endpoints return 403 and are not used. Evidence: `docs/evidence/required_checks/`.
- An empty required set for a base branch passes the status-check rule (nothing required). A required context missing on `head.sha` fails. The combined status `state` is not used alone because it reads `pending` when a commit has no statuses.
- Commit count is the number of commits the PR commits endpoint returns; it is capped at 250 and no extra call is made for larger PRs.
- A non-retryable 4xx on a single PR's child endpoint quarantines that PR as incomplete instead of failing the whole run.
- Closed-but-not-merged PRs are extracted to bronze and silver but excluded from `pr_compliance`.
- Archived repositories and forks are skipped.
- Bot-authored PRs (dependabot, renovate, etc.) are included and marked with `is_bot_author`.
- Silver is partitioned by the PR's `closed_at` date; bronze by the run's `data_interval_start` date.
- Default backfill window is 7 days (`pipeline.default_backfill_days` in `pipeline.yaml`); changed from 30 for API budget and faster verification.
- "12:00 AM" in the brief has no timezone, so it is read as midnight UTC.
- Merge status is derived from `merged_at IS NOT NULL` (the list endpoint has no `merged` field).

## Divergences from the brief

Every row below is a deliberate difference from [BRIEF.md](../BRIEF.md) or a stricter reading of it. Each must be repeated in `README.md` and `APPROACH.md` with the reason, and recorded in `docs/evidence/` when the implementation confirms or changes it.

- **Storage.**
  - Brief: "Storage: Local files (JSON/Parquet)"; extract "Save raw data to local JSON files" and "Save processed data to `.parquet` files".
  - We: raw data goes to a MinIO `bronze` bucket as NDJSON; processed data goes to a MinIO `silver` bucket as Delta tables (Parquet files plus a transaction log).
  - Why: the Medallion architecture with MinIO was chosen as the project's storage design.
  - Mitigation: `make samples` exports real `.json` and `.parquet` files into `samples/`, and the MinIO volume is bind-mounted so files are visible on disk.
  - Specs: [07_STORAGE.md](07_STORAGE.md), [13_DOCUMENTATION.md](13_DOCUMENTATION.md).

- **Raw file format.** The brief says JSON files; bronze uses NDJSON (`.ndjson`), one object per line in an envelope with `run_id` and `extracted_at`. Reason: far fewer files and faster reads. The API payload inside the envelope is unchanged. Spec: [07_STORAGE.md](07_STORAGE.md).

- **Where processed Parquet is produced.** The brief puts processed `.parquet` output in the extract task; here it is produced by the transform task (silver). Extract only writes bronze. Specs: [09_EXTRACT.md](09_EXTRACT.md), [10_TRANSFORM.md](10_TRANSFORM.md).

- **Code review rule.**
  - Brief: "at least one approved review".
  - We: at least one reviewer whose latest non-`COMMENTED` review is `APPROVED`, excluding the PR author. A later `CHANGES_REQUESTED` or `DISMISSED` cancels an approval.
  - Why: a literal count passes PRs whose approval was later dismissed, or self-approved.
  - Also stored: `approved_review_count` (the brief's raw count).
  - Spec: [10_TRANSFORM.md](10_TRANSFORM.md).

- **Status checks rule.**
  - Brief: "All required checks successful".
  - We: only required contexts for the PR `base.ref` (union of ruleset + classic protection) are evaluated; each must pass via a latest check run (`completed` + `success`/`skipped`/`neutral`) or a commit status (`success`). Empty required set passes; missing required context fails.
  - Why: Phase A probes showed the real required list is readable without Administration permission; treating every check as required was overly strict (e.g. frontend PRs with failing optional checks).
  - Spec: [10_TRANSFORM.md](10_TRANSFORM.md). Evidence: `docs/evidence/required_checks/`.

- **Which PRs are scored.** The brief says "compliance status for each PR". We score merged PRs only (`merged_at` not null). Closed-but-unmerged PRs are kept in bronze and silver. Why: the brief's compliance question is about code that reached the base branch. This is a reading of "closed, confirm merge status" and needs confirmation. Spec: [10_TRANSFORM.md](10_TRANSFORM.md).

- **Scope of extraction.**
  - Brief: fetch data from the organisation's repositories, with no time window.
  - We: incremental daily extraction by `updated_at`, plus a configurable backfill window (default 7 days), over non-fork, non-archived repositories.
  - Why: the full history of `home-assistant/core` alone is far larger than the 5,000 requests per hour budget allows (each PR needs at least four calls).
  - Spec: [09_EXTRACT.md](09_EXTRACT.md).

- **Tech stack.**
  - Brief lists "Output: PostgreSQL DB in a container / (optional: in-memory DuckDB)". We use Postgres only.
  - Brief lists "Pandas OR PySpark". We use Pandas, with `deltalake` for Delta tables. Not a divergence, but the choice must be justified in `APPROACH.md`: no JVM, smaller image, and the data volume does not need Spark.
  - Spec: [03_INFRA.md](03_INFRA.md).

- **Docker setup.** The official Airflow quick-start uses `CeleryExecutor`, Redis, a worker and flower. We use `LocalExecutor` with the apiserver, scheduler, Dag processor and metadata Postgres only. Why: a single-machine pipeline gains nothing from Celery, and fewer containers are easier to explain. Spec: [03_INFRA.md](03_INFRA.md).

- **Data contracts, MinIO, pre-commit, Make and the Medallion layout** are additions the brief does not mention. They do not change any required behaviour. Specs: [02](02_CODING_STANDARDS.md), [03](03_INFRA.md), [07](07_STORAGE.md), [08](08_SCHEMAS.md).

- **Summary statistics.** The brief lists them under Transform. They are logged by the transform task and persisted as gold SQL views (the queryable form). Cumulative numbers come from the views. Specs: [10_TRANSFORM.md](10_TRANSFORM.md), [11_LOAD.md](11_LOAD.md).

- **Alerting.** The brief asks for "alerting details". We provide a structured failure log event and an optional webhook; there is no email or on-call integration. Spec: [04_OBSERVABILITY.md](04_OBSERVABILITY.md).

## Brief conformance checklist

Before declaring a phase done, check each brief requirement below and note where it is satisfied. Anything not satisfied must appear in the divergences list above.

- **Extract** ([09_EXTRACT.md](09_EXTRACT.md), [05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md)):
  - PR fields: organisation, repository, number, title, state, `merged_at`, author login and id, `base.ref`, `head.ref`.
  - Reviews: list, state per review, approved review count.
  - Status: combined commit status, and check runs with name, conclusion and completed timestamp.
  - Commits: SHAs, commit count, commit author information.
  - Pagination beyond 10,000 results, rate limit handling via `X-RateLimit-*` headers, type hints, error handling and logging.
- **Transform** ([10_TRANSFORM.md](10_TRANSFORM.md), [08_SCHEMAS.md](08_SCHEMAS.md)):
  - Input schema predefined with JSON Schema and used to determine field types.
  - Output fields exactly as named in the brief: `pr_number`, `pr_title`, `author`, `repository`, `merged_at`, `code_review_passed`, `status_checks_passed`, `is_compliant`.
  - Summary statistics: total PRs, compliance rate, violations by repository.
- **Load** ([11_LOAD.md](11_LOAD.md)): Postgres container initialised with a structured schema; loading happens in a dedicated Airflow task.
- **Docker** ([03_INFRA.md](03_INFRA.md)): `docker-compose.yml` with Airflow 3.3.0, all dependencies configured, UI at http://localhost:8080.
- **Dag** ([12_ORCHESTRATION.md](12_ORCHESTRATION.md)): daily at 12:00 AM, tasks `extract >> transform >> load`, proper dependencies, error handling, comprehensive logging.
- **Source code** ([02_CODING_STANDARDS.md](02_CODING_STANDARDS.md)): clean, documented (docstrings on public classes and functions), typed, unified error handling and logging.
- **Documentation** ([13_DOCUMENTATION.md](13_DOCUMENTATION.md)): environment setup, logging format and alerting details, sample output files (`.json`, `.parquet`), a detailed `README.md`, `APPROACH.md`, the assumptions list, and `AI_USAGE.md` written by the author.
- **Bonus (last)** ([14_BONUS.md](14_BONUS.md)): concurrent API calls and retry with exponential backoff.
