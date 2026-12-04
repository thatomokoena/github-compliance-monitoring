# 00 - Overview

## Purpose

Defines the project context, architecture, working agreement, and how the numbered specs map to build phases. Read this first, then follow the specs in number order.

## Context

We are building the take-home assignment described in [BRIEF.md](../BRIEF.md): an Airflow-orchestrated pipeline that pulls pull request data from the public `home-assistant` GitHub organisation, determines whether each merged PR met code review and status check standards, and publishes the results to PostgreSQL.

Read `BRIEF.md` in full before starting. Where these specs and the brief differ, the divergences listed in [01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) are deliberate; call out anything that looks like it contradicts the brief rather than silently picking one.

The author will be questioned on every line of this code in a follow-up call. Prefer simple, explainable solutions over clever or exhaustive ones, and flag over-engineering instead of adding it.

The historical prompt that produced these specs is [prompts/REFINED_PROMPT.md](../prompts/REFINED_PROMPT.md) (superseded; kept for `AI_USAGE.md`).

## Design principles

- **Real payloads over documentation.** GitHub docs are the starting point. Contracts are drafted from captured payloads and reconciled in Phase 0 ([06_SAMPLE_PULL.md](06_SAMPLE_PULL.md)).
- **A gate after every phase.** Each phase is verified and logged before the next one builds on it.
- **NDJSON bronze.** One file per dataset per run per partition keeps file counts low and reads fast ([07_STORAGE.md](07_STORAGE.md)).
- **S3-compatible storage.** Local MinIO approximates a production S3 setup: same S3 client, bucket layout and object keys, with endpoint and credentials as the only environment differences. This has not been verified against AWS S3 ([03_INFRA.md](03_INFRA.md)).
- **Contracts and Make.** Contracts define each dataset once and enforce it at runtime ([08_SCHEMAS.md](08_SCHEMAS.md)). Make wraps the common tasks in single commands ([03_INFRA.md](03_INFRA.md)).

## Architecture

```mermaid
flowchart LR
  GitHubAPI[GitHub REST API] -->|extract| Bronze["MinIO bronze: NDJSON"]
  Bronze -->|transform| Silver["MinIO silver: Delta tables"]
  Silver -->|load| Gold["Postgres gold"]
```

One DAG, `github_compliance`, scheduled daily at 12:00 AM (midnight UTC), with three tasks: `extract >> transform >> load`. The schedule is an explicit `CronTriggerTimetable("0 0 * * *", timezone="UTC", interval=timedelta(days=1))`, not a bare cron string. Why and how: [12_ORCHESTRATION.md](12_ORCHESTRATION.md).

- **Extract** writes bronze. Plain Python plus the shared API client; no Pandas. Spec: [09_EXTRACT.md](09_EXTRACT.md).
- **Transform** validates against contracts, flattens to silver Delta tables, computes `pr_compliance`, and quarantines failures. Spec: [10_TRANSFORM.md](10_TRANSFORM.md).
- **Load** upserts `pr_compliance` into a dedicated Postgres container. Spec: [11_LOAD.md](11_LOAD.md).

## Working agreement

- Work in the phases below. At the end of each phase, stop and give a short summary: what was built, how it was verified, the evidence file path, and anything corrected along the way (hallucinated GitHub fields, Airflow 2 APIs, etc.) so it can be recorded in `AI_USAGE.md`.
- Phase 0 is a hard gate: do not lock the bronze storage format or write data contracts until the sample pull has been reviewed. Spec: [06_SAMPLE_PULL.md](06_SAMPLE_PULL.md).
- The GitHub API fields in [08_SCHEMAS.md](08_SCHEMAS.md) were taken from the official GitHub REST API docs (version `2026-03-10`). Treat them as the starting point for the contracts, but verify every field against the real payloads captured in Phase 0 and record each discrepancy. Do not rely on memory for field names.
- Verify every Airflow API, CLI command and config key against the Airflow **3.3.0** documentation listed in [12_ORCHESTRATION.md](12_ORCHESTRATION.md), not from memory. No Airflow 2 imports or parameters (`schedule_interval`, `airflow.operators.python`, `days_ago`, `execution_date`, etc.).
- The brief is the specification. [01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) lists every place we deliberately differ. If you find a new difference while building, add it there (and to `README.md` / `APPROACH.md` later) instead of silently choosing.
- Do not commit, push or open PRs unless explicitly asked.
- Log every verification run (DAG runs, test runs, `make` targets) into `docs/evidence/`.
- Do not write `AI_USAGE.md`; the author writes it.

## Spec index (build order)

| Spec | Title |
|------|-------|
| [00_OVERVIEW.md](00_OVERVIEW.md) | Overview (this file) |
| [01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) | Divergences, checklist, assumptions |
| [02_CODING_STANDARDS.md](02_CODING_STANDARDS.md) | Coding standards, tests, folder structure |
| [03_INFRA.md](03_INFRA.md) | Tech stack, Docker, Make |
| [04_OBSERVABILITY.md](04_OBSERVABILITY.md) | Logging and alerting |
| [05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md) | Shared GitHub client |
| [06_SAMPLE_PULL.md](06_SAMPLE_PULL.md) | Phase 0 hard gate |
| [07_STORAGE.md](07_STORAGE.md) | Bronze/silver layout, audit columns |
| [08_SCHEMAS.md](08_SCHEMAS.md) | API fields, contracts, output schema |
| [09_EXTRACT.md](09_EXTRACT.md) | Extract task |
| [10_TRANSFORM.md](10_TRANSFORM.md) | Transform task and compliance rules |
| [11_LOAD.md](11_LOAD.md) | Load task |
| [12_ORCHESTRATION.md](12_ORCHESTRATION.md) | Airflow Dag, schedule, backfills |
| [13_DOCUMENTATION.md](13_DOCUMENTATION.md) | README, APPROACH, samples |
| [14_BONUS.md](14_BONUS.md) | Concurrency, retry, conditional requests |

## Spec-to-phase map

| Phase | Specs | Gate |
|-------|-------|------|
| Phase 0 - Sample pull | [05](05_GITHUB_API_CLIENT.md), [06](06_SAMPLE_PULL.md) | Hard stop for review before bronze format and contracts are locked |
| Phase 1 - Environment | [02](02_CODING_STANDARDS.md), [03](03_INFRA.md), [04](04_OBSERVABILITY.md), skeleton from [12](12_ORCHESTRATION.md) | Stack healthy, Dag visible |
| Phase 2 - Extract | [09](09_EXTRACT.md) (uses [05](05_GITHUB_API_CLIENT.md), [07](07_STORAGE.md)) | Manual run + backfill; 24h data interval |
| Phase 3 - Contracts and transform | [07](07_STORAGE.md), [08](08_SCHEMAS.md), [10](10_TRANSFORM.md) | Idempotent silver + `pr_compliance` |
| Phase 4 - Load | [11](11_LOAD.md) | Silver and Postgres row counts match |
| Phase 5 - Documentation and samples | [13](13_DOCUMENTATION.md) | README, APPROACH, samples committed |
| Phase 6 - Bonus | [14](14_BONUS.md) | Only after Phases 0-5 work end to end |
