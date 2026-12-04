# Approach

Design decisions for the GitHub compliance monitoring pipeline, including where we deliberately diverge from [`BRIEF.md`](BRIEF.md).

## Context and principles

These five principles shape the rest of this document.

- **Real payloads over documentation.** The GitHub REST docs are the starting point, not the source of truth. Phase 0 found fields the docs mark as present but which are absent in practice (`statuses[].required`), and an empty field (`check_runs[].pull_requests`) that is empty for non-fork PRs too, not only forks. Contracts are therefore drafted from captured payloads, so both the pipeline and the AI agents building it work from observed data rather than memory of the schema. Phase 0 also confirmed the personal access token authenticates and reports the 5,000 requests/hour limit.
- **Phased delivery with a gate after each phase.** Each phase has its own verification step and evidence file. Phase 0 is a hard stop: the bronze format and data contracts are not locked until the real payloads have been reviewed. Each layer is tested on real data before the next one depends on it.
- **NDJSON for bronze.** Each run writes one `.ndjson` file per dataset per partition, with one JSON object per line. This means far fewer files than one-file-per-record, which are cheaper to list and read. Lines are appended as API pages arrive, so memory stays flat.
- **MinIO as S3-compatible storage.** Local MinIO approximates a production S3 setup: same S3 client, bucket layout and object keys, with endpoint and credentials as the only environment differences. This has not been verified against AWS S3.
- **Data contracts and Make.** Data contracts define each dataset's fields, types, enums and keys once, and the transform validates records against them so bad data is quarantined with a reason rather than silently skewing results. Make gives one command for each common task (`make up`, `make test`, `make backfill`), so setup and day-to-day use do not depend on remembering Docker, Airflow or pytest invocations.

## Goals

Run a daily Airflow job that:

1. Extracts closed/updated PRs and their reviews, commits, statuses, and check runs for `home-assistant`.
2. Scores merged PRs for code-review and status-check compliance.
3. Loads a queryable gold table plus summary views in Postgres.

Specs under [`specs/`](specs/) are the build contract. Payload reality was locked against Phase 0 captures summarised in [`docs/evidence/sample_pull/DISCREPANCIES.md`](docs/evidence/sample_pull/DISCREPANCIES.md).

## Why Pandas + `deltalake` (not PySpark)

The brief allows Pandas or PySpark. We chose Pandas with `deltalake` (delta-rs) and `pyarrow` because:

- No JVM in the Airflow image — smaller, faster local startup.
- Daily windows for this org fit comfortably in memory once flattened.
- Delta MERGE gives idempotent silver writes without standing up Spark.

## Medallion layout on MinIO

| Layer | Store | Format | Role |
| --- | --- | --- | --- |
| Bronze | MinIO | NDJSON envelopes | Untouched API payloads + run metadata |
| Silver | MinIO | Delta (Parquet + log) | Flattened tables + `pr_compliance` |
| Gold | Postgres | Relational + views | Upserted compliance for querying |

This differs from the brief’s “local JSON/Parquet” storage. `make samples` exports real `.json` and `.parquet` under `samples/` for submission, and MinIO data is bind-mounted on disk.

## Compliance rules (stricter than a literal brief reading)

**Code review.** Not “count of APPROVED ≥ 1”. For each reviewer (excluding the PR author), take the latest non-`COMMENTED` / non-`PENDING` review; the PR passes only if at least one such latest review is `APPROVED`. A later `CHANGES_REQUESTED` or `DISMISSED` cancels an earlier approval. `approved_review_count` still stores the raw APPROVED count.

**Status checks.** Required contexts come from rulesets + classic branch protection on the PR `base.ref` (readable with pull access; admin `/protection` endpoints return 403). Only those names are scored (`success` / `skipped` / `neutral` for check runs; `success` for statuses). Empty required set ⇒ pass; missing required context on `head.sha` ⇒ fail. Combined status `state` alone is unreliable when there are no statuses (`pending`).

**Scope.** Only merged PRs enter `pr_compliance`. Closed-unmerged PRs remain in bronze/silver for audit. Extraction is incremental by `updated_at` over non-fork, non-archived repos — full org history would exhaust the hourly rate limit.

## Orchestration choices

- Airflow **3.3.0 Task SDK** only; explicit `CronTriggerTimetable` with a one-day interval so each run has a real 24-hour window (bare cron in Airflow 3 has no interval).
- **LocalExecutor** (no Celery/Redis/flower): one machine, simpler compose, enough for this workload.
- Gold Postgres is **separate** from the Airflow metadata database.
- ODCS data contracts + JSON Schema validate bronze/silver shapes before MERGE.

## Divergences from the brief (summary)

Full table: [`specs/01_BRIEF_ALIGNMENT.md`](specs/01_BRIEF_ALIGNMENT.md). Also listed in [`README.md`](README.md).

- MinIO NDJSON/Delta instead of local JSON/Parquet (samples mitigate).
- Processed Parquet produced in **transform**, not extract.
- Stricter code-review and status-check rules; merged-only scoring.
- Incremental extraction window instead of unbounded org history.
- Postgres only (no DuckDB); Pandas not PySpark; LocalExecutor not Celery.
- Summary stats as gold SQL views (and transform logs); alerting via structured log + optional webhook.

## Assumptions

Same list as in the README / brief alignment: required checks from rulesets/classic protection; empty required set passes; commit count from the commits endpoint (≤250); quarantine incomplete PRs on non-retryable child 4xx; skip forks/archived repos; include bots with `is_bot_author`; silver partition by `closed_at`; bronze by `data_interval_start`; “12:00 AM” = midnight UTC; merge = `merged_at IS NOT NULL`.

## Bonus (Phase 6)

After the core pipeline was verified end to end, extract gained a bounded worker pool (`github.concurrency.max_workers`, default 8), transient 5xx/connection retries, and conditional ETag requests for the org repository list. On a fixed one-day window, concurrent extract was about **6.2×** faster than serial (`max_workers=1`) with matching `repos`/`prs` counts. Full method and retained bench JSON: [`BONUS.md`](BONUS.md).

## Evidence

Phase verification logs live under `docs/evidence/` (`phase0_run.md` … `phase6_run.md`, plus `sample_pull/` and `phase6_bench/`).
