# 04 - Observability

## Purpose

Defines the application JSON log format and alerting behaviour used by every component.

## Brief requirements covered

- "Comprehensive logging." / "Robust logging." / "Logging format and alerting details." ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Documentation, Dag)
- Divergence: alerting is a structured failure log event plus an optional webhook, not email or on-call ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md)).

## Decisions

- Single-line JSON logs with a fixed field set.
- `on_failure_callback` set once through Dag `default_args`.
- Slack-compatible webhook gated by an explicit config flag (`alerting.webhook.enabled`); when enabled, `ALERT_WEBHOOK_URL` is required (no "env var present" fallback).

## Specification

### Logging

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
- `job_id` is the Airflow run ID (same value as the bronze envelope `run_id`).
- `trigger` comes from the Dag run's `run_type` (for example scheduled, manual, backfill). Confirm the exact enum values in the Airflow 3.3.0 docs and map them in one place.
- Airflow's own task logs wrap our lines, so the UI shows our JSON as the message body. Our JSON lines must still be valid on their own.
- Implementation lives in `src/shared/logging/`.

### Alerting

- An Airflow `on_failure_callback` (set once through shared `default_dag_args` — wiring: [12_ORCHESTRATION.md](12_ORCHESTRATION.md)) emits a structured log event with `level=ERROR` and `event=alert.task_failed`, including DAG, task, run ID and exception.
- Airflow 3.3.0 only runs callbacks when a worker-driven state change happens (not when someone changes state from the UI or CLI), and callback errors and output appear in the Dag processor logs under `$AIRFLOW_HOME/logs/dag_processor/...`, not in the task log. Document this in the README alerting section and make sure the Dag processor logs are visible in the compose setup ([03_INFRA.md](03_INFRA.md), [13_DOCUMENTATION.md](13_DOCUMENTATION.md)).
- A Slack-compatible webhook is controlled by an explicit config flag (`alerting.webhook.enabled` in the pipeline’s `config/pipeline.yaml`). When enabled, `ALERT_WEBHOOK_URL` is required and the pipeline fails fast if it is missing.
- Implementation lives in `src/shared/alerting/`.

## Out of scope

- Email, PagerDuty, or other on-call integrations.
- Metrics exporters beyond what Airflow provides by default.

## Verification

- A deliberate task failure produces an `alert.task_failed` JSON line in the Dag processor logs.
- With `alerting.webhook.enabled=true` and a missing `ALERT_WEBHOOK_URL`, startup or task setup fails fast.
- With the webhook enabled and a URL set, a failure delivers a Slack-compatible payload (can use a catch webhook for local demo).
- Document the callback logging location in the README.

## Open questions

- Exact Airflow 3.3.0 `run_type` enum values to map into `trigger`.
