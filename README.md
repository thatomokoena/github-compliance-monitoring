# GitHub compliance monitoring

Airflow 3.3.0 pipeline that extracts pull-request data for the `home-assistant` GitHub organisation, scores code-review and status-check compliance, and loads results into Postgres.

Specs under [`specs/`](specs/) are the build contract. [`BRIEF.md`](BRIEF.md) is the assignment. Deliberate brief divergences live in [`specs/01_BRIEF_ALIGNMENT.md`](specs/01_BRIEF_ALIGNMENT.md). Bonus concurrency / retry / ETag work and the performance report are in [`BONUS.md`](BONUS.md) ([`specs/14_BONUS.md`](specs/14_BONUS.md)).

## Environment setup

1. Copy `.env.example` → `.env` and fill every required value (no defaults).
2. Create a local venv and install deps (for `make test` / `make lint`):

   ```bash
   python3.12 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

3. Start the stack:

   ```bash
   make up
   ```

4. Open the Airflow UI at [http://localhost:8080](http://localhost:8080) (port from `AIRFLOW_UI_PORT`). Log in with `_AIRFLOW_WWW_USER_USERNAME` / `_AIRFLOW_WWW_USER_PASSWORD`.

Other useful targets: `make down`, `make clean` (also removes volumes), `make logs`, `make test`, `make lint`, `make trigger`, `make psql`, `make samples`.

## Architecture

```text
GitHub REST API
      │
      ▼
 extract  ──► MinIO bronze (NDJSON envelopes)
      │
      ▼
 transform ──► MinIO silver (Delta / Parquet + transaction log)
      │         domain rules → pr_compliance
      ▼
 load     ──► gold Postgres (gold.pr_compliance + summary views)
```

- **Orchestration:** Airflow 3.3.0 Task SDK (`airflow.sdk`), `LocalExecutor`, SimpleAuthManager. Dag `github_compliance`: `extract >> transform >> load`, midnight UTC daily with a 24-hour data interval.
- **Shared platform:** `src/shared/` (HTTP client, storage, contracts, logging, alerting, Dag defaults).
- **Pipeline:** `src/github_compliance/` (API extension, bronze/silver/gold, domain rules, contracts, colocated Dag).
- **Gold views:** `gold.compliance_summary`, `gold.violations_by_repository`.

## Logging format

Application logs are single-line JSON:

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

- `event` uses `<task>.<action>` (for example `extract.started`, `load.complete`).
- `job_id` matches the Airflow run ID / bronze envelope `run_id`.
- Airflow wraps these lines in its own task log; the JSON body stays valid on its own.

## Alerting

- Task failures run an `on_failure_callback` (via shared Dag `default_args`) that emits `event=alert.task_failed` at ERROR.
- **Airflow 3.3.0 caveat:** callbacks run only on worker-driven state changes (not UI/CLI state edits). Callback output lands in **Dag processor** logs under `$AIRFLOW_HOME/logs/dag_processor/...`, not the task log. Use `make logs` / the `airflow-dag-processor` service logs to inspect them.
- Optional Slack-compatible webhook: set `alerting.webhook.enabled: true` in `src/github_compliance/config/pipeline.yaml` and provide `ALERT_WEBHOOK_URL`. When enabled, a missing URL fails fast.

## Backfills

```bash
# Preview dates that would be created
make backfill FROM=2026-11-30 TO=2026-12-01 DRY_RUN=1

# Create backfill runs (default reprocess behaviour: failed)
make backfill FROM=2026-11-30 TO=2026-12-01

# Force reprocess of completed and failed logical dates
make backfill FROM=2026-11-30 TO=2026-12-01 REPROCESS=completed
```

Reprocess behaviours (`airflow backfill create --reprocess-behavior`):

| Value | Meaning |
| --- | --- |
| `none` | Skip logical dates that already have a run |
| `failed` | Rerun only failed runs (Makefile default) |
| `completed` | Rerun completed and failed runs |

Backfill `max_active_runs` is set to `1` (same as the Dag) so runs do not compete for the GitHub rate limit.

### Bundle version note (Airflow 3.3.0)

Backfilled runs use the **latest** Dag bundle version by default. Cleared or rerun runs use the **original** version unless `run_on_latest_version` / `rerun_with_latest_version` is set. After code changes, prefer a new backfill (or explicit latest-version rerun) over clearing an old run if you need the new code.

Manual trigger of the current interval:

```bash
make trigger
```

## Samples

```bash
make samples
```

Writes real artefacts under `samples/`:

- `samples/bronze/*.json` — capped JSON arrays of bronze envelopes (from MinIO NDJSON)
- `samples/silver/*.parquet` — silver Delta tables exported as Parquet
- `samples/MANIFEST.json` — file list

This mitigates the brief’s local JSON/Parquet storage expectation.

## Divergences from the brief

See also [`specs/01_BRIEF_ALIGNMENT.md`](specs/01_BRIEF_ALIGNMENT.md) and [`APPROACH.md`](APPROACH.md).

- **Storage.** Brief: local JSON/Parquet. We: MinIO bronze NDJSON + silver Delta. Mitigation: `make samples` and a bind-mounted MinIO data dir.
- **Raw format.** Brief: JSON files. We: NDJSON envelopes (`.ndjson`) with untouched API `payload`.
- **Where Parquet is produced.** Brief: in extract. We: in transform (silver); extract only writes bronze.
- **Code review rule.** Brief: at least one approved review. We: latest non-`COMMENTED` review per reviewer is `APPROVED`, excluding the PR author; later `CHANGES_REQUESTED` / `DISMISSED` cancels approval. Still store `approved_review_count`.
- **Status checks.** Brief: all required checks successful. We: evaluate only the required contexts for the PR `base.ref` (union of rulesets + classic branch protection, readable with pull access). Passing conclusions stay `success` / `skipped` / `neutral` (statuses: `success`). An empty required set passes. Admin-only protection endpoints are not used.
- **Which PRs are scored.** Merged PRs only (`merged_at` not null). Closed-unmerged rows stay in bronze/silver.
- **Extraction scope.** Incremental by `updated_at` over non-fork, non-archived repos (not full org history) because of rate limits.
- **Tech stack.** Postgres only (no DuckDB). Pandas + `deltalake` (not PySpark).
- **Docker.** `LocalExecutor` without Celery/Redis/flower.
- **Summary statistics.** Logged in transform and queryable as gold SQL views.
- **Alerting.** Structured failure log + optional webhook (no email/on-call).
- **Additions** the brief does not require: data contracts, MinIO, Medallion layout, Make, pre-commit.

## Assumptions

- Required checks are read via rulesets (`/rules/branches/{branch}`) and classic `branches/{branch}.protection` (pull access). Admin `/protection` endpoints return 403 and are not used.
- An empty required set for a base branch passes the status-check rule; a required name missing on `head.sha` fails. Combined status `state` is not used alone.
- Commit count comes from the PR commits endpoint (capped at 250; no extra call).
- A non-retryable 4xx on a PR child endpoint quarantines that PR instead of failing the whole run.
- Closed-but-not-merged PRs are extracted but excluded from `pr_compliance`.
- Archived repositories and forks are skipped.
- Bot-authored PRs are included and flagged with `is_bot_author`.
- Silver is partitioned by PR `closed_at`; bronze by the run’s `data_interval_start` date.
- Default configurable backfill window is set in `pipeline.default_backfill_days` (currently `7` in `pipeline.yaml`).
- “12:00 AM” is midnight UTC.
- Merge status is `merged_at IS NOT NULL` (list endpoint has no `merged` field).

## Project layout

```text
src/shared/                 Cross-pipeline platform
src/github_compliance/      Pipeline (api, bronze, silver, gold, domain, dags, contracts)
sql/init/                   Gold Postgres schema + views
samples/                    Exported .json / .parquet for submission
specs/                      Implementation specs
docs/evidence/              Phase verification logs (local)
```

`AI_USAGE.md` is owned by the author (not generated by the coding agent).
