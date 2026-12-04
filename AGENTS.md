# AGENTS.md

Context for AI coding tools working on this repository.

## Project

Airflow 3.3.0 pipeline that extracts GitHub pull request data for `home-assistant`, evaluates code-review and status-check compliance, and loads results into Postgres. Specs in `specs/` are the build contract; `BRIEF.md` is the assignment. Deliberate brief divergences live in `specs/01_BRIEF_ALIGNMENT.md`.

## Non-negotiables

- Do not commit, push, or open PRs unless explicitly asked.
- Fail fast on missing config/env. No fallback defaults for required values.
- Airflow 3 Task SDK only (`airflow.sdk`). No Airflow 2 APIs (`schedule_interval`, `airflow.operators.python`, `days_ago`, `execution_date`).
- Verify GitHub fields against Phase 0 payloads in `docs/evidence/sample_pull/` (local, gitignored).
- Do not write `AI_USAGE.md` unless the author asks.

## Stack

- Airflow 3.3.0, LocalExecutor, SimpleAuthManager
- MinIO bronze (NDJSON) / silver (Delta)
- Gold Postgres (separate from Airflow metadata DB)
- Pandas + deltalake + pyarrow

## Layout

- `src/shared/` — cross-pipeline platform (`HttpClient`, storage I/O, logging, alerting, contract engine, Airflow defaults).
- `src/<pipeline>/` — self-contained pipeline (`api/` extension, `config/`, `dags/`, `orchestration.py`, `domain/`, bronze/silver/gold).
- Airflow discovers Dags under `src/` (`DAGS_FOLDER`); `src/.airflowignore` limits parsing to `*/dags/`.

## Commands

- `make up` / `make down` / `make clean`
- `make test` / `make lint`
- `make trigger` / `make backfill FROM=YYYY-MM-DD TO=YYYY-MM-DD`
- `make samples` — export `samples/bronze/*.json` and `samples/silver/*.parquet`
- `make psql`
