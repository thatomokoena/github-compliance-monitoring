# 12 - Orchestration

## Purpose

Specifies the Airflow 3.3.0 Dag authoring rules, schedule/timetable, callbacks wiring, backfills, and features deliberately not used.

## Brief requirements covered

- "Scheduled daily at 12:00 AM."
- "At least three tasks: `extract → transform → load`."
- "Proper dependencies and error handling." / "Comprehensive logging."
- ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Dag)

## Decisions

- Task SDK: `from airflow.sdk import dag, task`.
- Explicit `CronTriggerTimetable("0 0 * * *", timezone="UTC", interval=timedelta(days=1))` — not a bare cron string (bare cron in Airflow 3 has no data interval).
- `catchup=False`, `max_active_runs=1`.
- XCom carries only small metadata; data moves through MinIO.
- Do not use 3.3.0 state store, Java/Go SDK, asset partition mappers, pluggable retry policies, or `@result`.

## Specification

### Documentation consulted

- [Airflow 3.3.0 release blog](https://airflow.apache.org/blog/airflow-3.3.0/)
- [Running Airflow in Docker](https://airflow.apache.org/docs/apache-airflow/3.3.0/howto/docker-compose/index.html) and the official [`docker-compose.yaml`](https://airflow.apache.org/docs/apache-airflow/3.3.0/docker-compose.yaml)
- [Dags](https://airflow.apache.org/docs/apache-airflow/3.3.0/core-concepts/dags.html), [Timetables](https://airflow.apache.org/docs/apache-airflow/3.3.0/authoring-and-scheduling/timetable.html), [Cron and time intervals](https://airflow.apache.org/docs/apache-airflow/3.3.0/authoring-and-scheduling/cron.html)
- [Backfill](https://airflow.apache.org/docs/apache-airflow/3.3.0/core-concepts/backfill.html)
- [Callbacks](https://airflow.apache.org/docs/apache-airflow/3.3.0/administration-and-deployment/logging-monitoring/callbacks.html)

Compose/Docker details: [03_INFRA.md](03_INFRA.md). Alerting behaviour: [04_OBSERVABILITY.md](04_OBSERVABILITY.md).

### Authoring rules

- Import from the Task SDK: `from airflow.sdk import dag, task` (and `DAG` if using the context manager). Anything under `airflow.operators.*`, `airflow.decorators` or `airflow.utils.dates` is Airflow 2 style. Standard operators, if needed at all, come from `airflow.providers.standard`.
- Timetable classes come from `airflow.timetables.trigger` (e.g. `CronTriggerTimetable`).
- Define the Dag with the `@dag` decorator and call the decorated function at module top level; Airflow only loads Dags found at the top level of a Dag file.
- Set `catchup=False` explicitly (history is loaded with backfills) and `max_active_runs=1`, so runs do not compete for the GitHub rate limit or write the same Delta tables at the same time.
- Keep module-level code in Dag files cheap. Do not read Variables, Connections or call APIs at import time.
- Pass only small metadata between tasks through XCom (object-store paths, counts, run identifiers), never DataFrames or record lists. Data moves through MinIO.
- The configuration is read from the pipeline’s `config/pipeline.yaml` (via `PIPELINE_CONFIG_PATH`) and environment variables inside the tasks, with no fallbacks for required values.
- Dag definitions live under `src/<pipeline>/dags/`. Cross-pipeline defaults (`catchup`, `max_active_runs`, failure callback, daily timetable helper) live in `src/shared/orchestration.py`; pipeline-specific constants (`DAG_ID`, cron, tags) live in that pipeline’s `orchestration.py`.
- Use the run context (`data_interval_start`, `data_interval_end`, `run_id`, `dag_run.run_type`) from the Task SDK context rather than `datetime.now()`, so reruns and backfills are deterministic.
- Features new in 3.3.0 that we deliberately do **not** use: the task and asset state store, the Java/Go Task SDK, asset partition mappers, pluggable retry policies and `@result`. An extract that is retried reruns its window from scratch and overwrites its own bronze file, so checkpoint state adds nothing.

### Schedule and data interval

- In Airflow 3, a bare cron string such as `schedule="0 0 * * *"` resolves to `CronTriggerTimetable`, which has **no data interval**: `data_interval_start` equals `data_interval_end`, both being the trigger time. Our incremental extraction needs a real window, so the Dag must use an explicit `CronTriggerTimetable("0 0 * * *", timezone="UTC", interval=timedelta(days=1))`. Each run then covers the 24 hours before the 12:00 AM trigger. Do not use `CronDataIntervalTimetable` (it anchors `logical_date` to the start of the interval and behaves differently when a Dag is paused and resumed).
- The `run_id` and `logical_date` of a trigger-timetable run are the trigger time.
- "12:00 AM" is midnight UTC ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md)).
- Add a unit test for the Dag that asserts the timetable class, cron expression, timezone and interval.
- Tasks: `extract >> transform >> load`.

### Callbacks

- Task and Dag callbacks (`on_failure_callback`, `on_success_callback`, `on_retry_callback`, `on_execute_callback`, `on_skipped_callback`) accept a function or a list of functions and receive a context mapping (for example `run_id`, `task_instance_key_str`).
- Wire `on_failure_callback` once through `default_args`. Behaviour and 3.3.0 caveats: [04_OBSERVABILITY.md](04_OBSERVABILITY.md).

### Backfills

- Command (CLI, run inside an Airflow container): `airflow backfill create --dag-id github_compliance --from-date <date> --to-date <date> --reprocess-behavior <none|failed|completed> --max-active-runs 1`. Optional flags: `--run-backwards`, `--dry-run`, `--dag-run-conf`. The same is available from the UI (Trigger, then Backfill).
- Reprocess behaviour: `none` skips logical dates that already have a run, `failed` reruns only failed ones, `completed` reruns completed and failed ones. The Makefile target defaults to `failed`; document how to force a full reprocess with `completed`.
- Backfill `max_active_runs` is separate from the Dag's `max_active_runs`; set both to 1 for this project.
- In 3.3.0 backfilled runs use the latest Dag bundle version by default, while cleared or rerun runs use the original version unless `run_on_latest_version` or `rerun_with_latest_version` says otherwise. Document this in the README, because it matters when code changes between runs.
- Run a `--dry-run` first in the verification step to record which dates would be created.
- Makefile: `backfill FROM=<date> TO=<date>` and `DRY_RUN=1` ([03_INFRA.md](03_INFRA.md)).

## Out of scope

- Bonus concurrency inside tasks ([14_BONUS.md](14_BONUS.md)).
- Celery / multi-worker deployment ([03_INFRA.md](03_INFRA.md)).

## Verification

- Phase 1: Dag skeleton imports, shows expected schedule, timetable unit test passes.
- Phase 2: manual run + dry-run backfill + 1-day backfill; logged interval is 24 hours wide.
- Evidence in `docs/evidence/`.

## Open questions

- Confirm LocalExecutor + dag-processor combination in 3.3.0 docs when implementing compose ([03_INFRA.md](03_INFRA.md)).
