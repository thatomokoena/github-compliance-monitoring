# Approach

Design decisions for the GitHub compliance monitoring pipeline, including where we deliberately diverge from [`BRIEF.md`](BRIEF.md).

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

**Status checks.** Branch-protection required lists need admin rights (confirmed absent/`required` missing on statuses in Phase 0). All check runs and commit statuses on `head.sha` must complete successfully (`success` / `skipped` / `neutral`). Zero checks ⇒ fail. Combined status `state` alone is unreliable when there are no statuses (`pending`).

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

Same list as in the README / brief alignment: treat all checks as required; empty checks fail; commit count from the commits endpoint (≤250); quarantine incomplete PRs on non-retryable child 4xx; skip forks/archived repos; include bots with `is_bot_author`; silver partition by `closed_at`; bronze by `data_interval_start`; “12:00 AM” = midnight UTC; merge = `merged_at IS NOT NULL`.

## Evidence

Phase verification logs live under `docs/evidence/` (`phase0_run.md` … `phase4_run.md`, plus `sample_pull/`).
