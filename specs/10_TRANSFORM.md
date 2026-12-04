# 10 - Transform

## Purpose

Specifies the silver transform task: reading bronze, contract validation, flattening, compliance rules, summary statistics, and Phase 3 verification.

## Brief requirements covered

- "Using Pandas" / predefined `json-schema` / compliance status / output fields / summary statistics.
- Validation rules: at least one approved review; all required checks successful (interpreted per [01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md)).
- ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Transform)

## Decisions

- Read bronze only through `BronzeReader` ([07_STORAGE.md](07_STORAGE.md)).
- ODCS → JSON Schema used at runtime for validation ([08_SCHEMAS.md](08_SCHEMAS.md)).
- Score merged PRs only (`merged_at` not null).
- Review and status-check rules as listed below (stricter than literal brief where documented).
- Idempotent Delta MERGE on natural keys.
- Summary stats logged on completion; cumulative queryable form is gold views ([11_LOAD.md](11_LOAD.md)).
- A bronze contract violation (schema, enum, timestamp, or duplicate primary key) quarantines the record and marks the whole PR incomplete so it is never scored.
- An unattributable violation (missing/invalid `owner`/`repo`/`pr_number`) fails the transform task.
- `silver_pr_compliance` rows are validated before Delta MERGE; a violation or duplicate key fails the task (our own bug).

## Specification

### Pipeline steps

1. Read bronze through `BronzeReader` ([07_STORAGE.md](07_STORAGE.md)).
2. Validate each bronze dataset against its JSON Schema (`ContractValidator.partition`) and primary-key uniqueness (`find_duplicates`).
3. Route schema/duplicate failures to `quarantine` with the failure reason; add the PR to `incomplete_keys`.
4. Quarantine `extraction_errors` rows as incomplete (reason uses extract payload keys `url` and `status`).
5. Flatten valid envelopes into silver Delta tables: `pull_requests`, `reviews`, `pull_request_commits`, `commit_statuses`, `check_runs`, `branch_required_checks`.
6. Compute `pr_compliance` for merged PRs that are not in `incomplete_keys`, joining required checks by `(organization, repository, base_ref)`.
7. Validate `pr_compliance` against `silver_pr_compliance` (schema + uniqueness); fail the task on violation.
8. Writes are idempotent: Delta MERGE on natural keys so rerunning a day does not duplicate rows.
9. Apply audit columns via `add_audit_columns` ([07_STORAGE.md](07_STORAGE.md)).
10. Completion log event includes summary statistics: total PRs, compliant PRs, compliance rate, violations by repository, quarantine row count, and `incomplete_prs` ([04_OBSERVABILITY.md](04_OBSERVABILITY.md)).

### Compliance rules

- **Code review passed:**
  - Use reviews with a non-null `user`, a `submitted_at`, and a state other than `PENDING`.
  - Order each reviewer's reviews by `submitted_at`, then `id`, and keep their latest review, ignoring `COMMENTED`. Exclude the PR author (compare `user.id`).
  - Passed if at least one of those latest reviews is `APPROVED`. A later `CHANGES_REQUESTED` or `DISMISSED` from the same reviewer overrides their earlier approval.
  - Also store `approved_review_count` (the raw number of `APPROVED` reviews, as the brief asks); the compliance decision does not use it.
- **Status checks passed:**
  - Build the required context set for the PR's `base.ref` as the union of ruleset and classic protection names from bronze `branch_required_checks`.
  - Only those names are evaluated. Prefer a check run (latest per name) over a commit status when both exist for the same name.
  - A required check run must have `status = completed` and `conclusion` in `success`, `skipped` or `neutral`. A required commit status must have `state = success`.
  - A required name with neither artefact on `head.sha` **fails**. An empty required set **passes**.
  - Missing `branch_required_checks` for the PR's base ref quarantines the PR as incomplete (no fallback).
- **Compliant:** both of the above are true.
- Also store `commit_count` (number of commits returned for the PR). The endpoint caps at 250, so PRs that hit the cap log a warning.
- Also store `required_checks` (sorted list) and `required_checks_source` (`ruleset` / `classic` / `both` / `none`).

Output columns: [08_SCHEMAS.md](08_SCHEMAS.md). Domain logic lives under `src/github_compliance/domain/`.

### Incomplete extractions and contract failures

- PRs with `extraction_errors` from extract ([09_EXTRACT.md](09_EXTRACT.md)) are quarantined as incomplete rather than scored.
- PRs with any bronze contract violation (including a duplicated primary key in the batch) are also incomplete and not scored.
- Because bronze is retained, fixing a contract and re-running transform for that day scores the PR without re-calling GitHub.

## Out of scope

- Gold upsert and SQL views ([11_LOAD.md](11_LOAD.md)).
- Live `datacontract test` against MinIO/Postgres.

## Verification (Phase 3)

- ODCS contracts for the seven bronze datasets and `silver_pr_compliance` (drafted from [08_SCHEMAS.md](08_SCHEMAS.md) and reconciled against Phase 0 / required-checks evidence).
- Generated JSON Schema committed and loaded at runtime; `make contracts-check` clean.
- Silver Delta tables, quarantine, and `pr_compliance` populated.
- Idempotency: run the same day twice; row counts and keys do not duplicate.
- Evidence in `docs/evidence/` (including `contract_replay_phase0.md`).

## Open questions

- Confirm merged-only scoring vs "each PR" wording ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md)).
