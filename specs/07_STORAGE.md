# 07 - Storage

## Purpose

Defines bronze NDJSON layout, silver Delta layout, partitioning, and audit columns. Final bronze line shape is confirmed after Phase 0 ([06_SAMPLE_PULL.md](06_SAMPLE_PULL.md)).

## Brief requirements covered

- "Save raw data to local JSON files." / "Save processed data to `.parquet` files." / "Storage: Local files (JSON/Parquet)."
- Divergences: MinIO + NDJSON + Delta; Parquet produced in transform ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md)).

## Decisions

- Bronze: NDJSON (`.ndjson`) envelopes in MinIO `bronze` bucket; one file per dataset per run per partition. Why NDJSON: one JSON object per line means one object can be read as a table in a single call, and lines can be appended as API pages arrive, so memory stays flat. Fewer, larger objects also avoid thousands of small files on disk.
- Silver: Delta tables in MinIO `silver` bucket; MERGE on natural keys for idempotency.
- Partition scheme: `dataset=<name>/year=YYYY/month=MM/day=DD` with zero-padded month and day.
- Bronze partition date = run `data_interval_start` date. Silver partition date = PR `closed_at` date.
- Audit columns defined once via `add_audit_columns`; `file_location` added only by `BronzeReader` (Pandas has no `input_file_name()`).

## Specification

### Bronze NDJSON

- Store API responses in the bronze bucket as **NDJSON** (`.ndjson`, one JSON object per line), **with no changes to the API payload**.
- Write one file per dataset per run per partition (not one file per PR or per API response), appending lines as pages arrive so memory stays flat.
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

### Partitioning and file naming

- Partitioning: `dataset=<name>/year=YYYY/month=MM/day=DD`, with month and day zero-padded (`month=03`, `day=07`). Partition columns are strings so the padding is preserved.
- Bronze partitions use the date of the run's `data_interval_start` (the day the data covers, not the day the task ran; the actual fetch time is in `extracted_at`). File name: `<run_id>.ndjson` (sanitised for object keys), e.g. `dataset=pull_requests/year=2026/month=12/day=03/<run_id>.ndjson`. Rerunning the same run overwrites its own file, so reruns do not duplicate data.
- Silver partitions use the PR's `closed_at` date (equal to the merge date for merged PRs). Child tables (reviews, commits, statuses, check runs) use their parent PR's `closed_at`.

### Silver Delta and quarantine

- Flatten into silver Delta tables: `pull_requests`, `reviews`, `pull_request_commits`, `commit_statuses`, `check_runs`, plus `pr_compliance` (see [08_SCHEMAS.md](08_SCHEMAS.md), [10_TRANSFORM.md](10_TRANSFORM.md)).
- Writes are idempotent: Delta MERGE on natural keys so rerunning a day does not duplicate rows.
- Records that fail contracts go to a `quarantine` dataset with the failure reason.

### BronzeReader

- Read bronze through a single `BronzeReader` class that reads each `.ndjson` object from MinIO (`pd.read_json(..., lines=True)` or `pyarrow.json`) and adds the `file_location` audit column.
- Pandas has no equivalent of PySpark's `input_file_name()`, so the reader sets it explicitly per file (`s3://bronze/<object key>`).
- No other code reads bronze.

### Audit columns

Every silver table, the quarantine dataset and `gold.pr_compliance` carry:

- `run_id` - Airflow run ID of the extraction that produced the source record (from the bronze envelope).
- `extracted_at` - UTC timestamp when the record was fetched from the API (from the bronze envelope).
- `file_location` - full `s3://bronze/...` path of the NDJSON file the record was read from (added by `BronzeReader`, never stored in bronze).

Silver and gold additionally carry `processed_at` / `loaded_at` (UTC), set by the transform and load tasks. A single `add_audit_columns` helper in `src/shared/audit/` applies them, so the column names and types are defined in one place. Audit columns are part of the data contracts ([08_SCHEMAS.md](08_SCHEMAS.md)).

Helpers live under `src/shared/storage/` (MinIO, NDJSON writer, BronzeReader, Delta helpers).

## Out of scope

- Gold Postgres schema ([11_LOAD.md](11_LOAD.md)).
- Endpoint list and incremental window ([09_EXTRACT.md](09_EXTRACT.md)).

## Verification

- After Phase 0 review, locked envelope shape matches the draft files under `docs/evidence/sample_pull/`.
- Rerunning the same Airflow run overwrites the same bronze object keys (no duplicate files).
- Transform reads only via `BronzeReader` and every silver/quarantine/gold row carries the audit columns.

## Open questions

- Final parent keys per dataset (locked after Phase 0).
- Confirm envelope vs any review feedback on bronze line shape.
