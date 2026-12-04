# 11 - Load

## Purpose

Specifies the gold load task: Postgres schema, upsert of `pr_compliance`, summary views, and Phase 4 verification.

## Brief requirements covered

- "Initialise PostgreSQL container with a structured schema for the output table."
- "Load data into the table on a dedicated Airflow task."
- Summary statistics (queryable form as views; also logged in transform).
- ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Load)

## Decisions

- Dedicated gold Postgres container, separate from Airflow metadata DB ([03_INFRA.md](03_INFRA.md)).
- Schema created by init scripts in `sql/init/` when the container starts.
- Upsert keyed on `(organization, repository, pr_number)`.
- Summary statistics exposed as SQL views; transform still logs per-run stats ([10_TRANSFORM.md](10_TRANSFORM.md)).

## Specification

### Load task

- Upsert `pr_compliance` from silver into Postgres `gold.pr_compliance`, keyed on `(organization, repository, pr_number)`.
- Columns: [08_SCHEMAS.md](08_SCHEMAS.md), including audit columns ([07_STORAGE.md](07_STORAGE.md)); set `loaded_at` via `add_audit_columns`.
- Dedicated Airflow task in the `extract >> transform >> load` chain ([12_ORCHESTRATION.md](12_ORCHESTRATION.md)).
- Implementation: `src/github_compliance/gold/load.py`.

### Schema and views

- Init scripts in `sql/init/` create the structured schema on container start.
- Summary statistics are SQL views:
  - `gold.compliance_summary` - total PRs, compliant PRs, compliance rate
  - `gold.violations_by_repository` - non-compliant PR count per repository, split by failure type

## Out of scope

- Bronze/silver storage ([07_STORAGE.md](07_STORAGE.md)).
- Compliance computation ([10_TRANSFORM.md](10_TRANSFORM.md)).

## Verification (Phase 4)

- Gold schema and views exist after `make up` / fresh gold Postgres init.
- After a full DAG run, row counts match between silver `pr_compliance` and Postgres.
- Query `gold.compliance_summary` and `gold.violations_by_repository` successfully.
- Evidence in `docs/evidence/`.

## Open questions

None.
