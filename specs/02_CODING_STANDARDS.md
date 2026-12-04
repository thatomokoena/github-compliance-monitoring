# 02 - Coding standards

## Purpose

Defines how code is written, typed, tested and laid out. Applies to every later phase.

## Brief requirements covered

- "Clean, documented, typed Python code." / "Best practices applied." / "Unified error handling and logging." ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Source code)
- "Data engineering best practices, OOP."

## Decisions

- Object-oriented, typed Python (`mypy --strict` must pass).
- Fail fast on missing or invalid configuration. No fallback defaults for values we expect to exist.
- Pre-commit only; no CI workflows (divergence: addition beyond the brief).
- Docstrings on public classes and functions.

## Specification

### Language and style

- Object-oriented Python with type hints everywhere public surfaces are defined.
- `mypy --strict` must pass.
- Fail fast on missing or invalid configuration. No fallback defaults for values we expect to exist.
- Public classes and functions have docstrings.
- Unified error handling and logging (logging shape: [04_OBSERVABILITY.md](04_OBSERVABILITY.md)).

### Pre-commit hooks

- `ruff` (format + lint) for Python
- `yamllint` for YAML
- `mypy --strict`
- `datacontract lint` for every contract in `contracts/`

### Testing

- Unit tests with pytest for:
  - compliance rules ([10_TRANSFORM.md](10_TRANSFORM.md))
  - the API client: pagination, rate limit handling, header merging ([05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md))
  - contract validation ([08_SCHEMAS.md](08_SCHEMAS.md))
- A DAG import/structure test under `tests/airflow/`, including the timetable assertions in [12_ORCHESTRATION.md](12_ORCHESTRATION.md).

### Folder structure

```
github-compliance-monitoring/
├── src/
│   ├── shared/                    Cross-pipeline platform (import: shared.*)
│   │   ├── api/                   HttpClient base, exceptions, Link pagination
│   │   ├── alerting/              Failure callback and webhook sender
│   │   ├── data_contract/         Contract evaluation engine (assets live per pipeline)
│   │   ├── audit/                 add_audit_columns helper
│   │   ├── logging/               JSON log formatter
│   │   ├── storage/               MinIO, NDJSON writer, BronzeReader, Delta helpers
│   │   ├── config.py              StorageConfig, AlertingConfig, shared load helpers
│   │   └── orchestration.py       Cross-pipeline Dag defaults / timetable helper
│   └── github_compliance/         Self-contained pipeline
│       ├── api/                   GitHubClient(HttpClient)
│       ├── config/pipeline.yaml   Pipeline-owned settings
│       ├── config.py              GitHubConfig + load_pipeline_config
│       ├── orchestration.py       DAG_ID / cron / tags for this Dag
│       ├── dags/github_compliance.py
│       ├── contracts/             ODCS + generated jsonschema for this pipeline
│       ├── bronze/extract.py
│       ├── silver/transform.py
│       ├── gold/load.py
│       └── domain/                Compliance rules and typed models
├── airflow/                       Runtime only (airflow.cfg, plugins, auth) — no Dag source
├── sql/init/                      Gold schema and summary views
├── tests/
│   ├── unit/
│   └── airflow/
├── samples/                       Exported .json and .parquet for submission
├── docs/evidence/                 Run logs and the Phase 0 sample pull
├── prompts/                       Historical prompts (referenced from AI_USAGE.md)
├── specs/                         Numbered build specifications (this folder)
├── Dockerfile
├── docker-compose.yml
├── Makefile
├── pyproject.toml
├── .pre-commit-config.yaml
├── .env.example
├── AGENTS.md                      Context file for AI tools (the brief asks to include it)
├── AI_USAGE.md                    Written by the author, not by the agent
├── APPROACH.md                    The brief's "brief document explaining your approach"
└── README.md
```

## Out of scope

- CI workflows (`.github/workflows`)
- Scenario fixtures, SLA/sweep DAGs, late-arrival handling, reconciliation tables (trimmed from earlier prompt drafts)

## Verification

- `pre-commit run --all-files` passes once hooks are configured.
- `mypy --strict` and `pytest` pass for the packages that exist in the current phase.

## Open questions

None.
