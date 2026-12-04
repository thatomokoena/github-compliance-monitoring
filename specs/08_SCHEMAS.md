# 08 - Schemas and contracts

## Purpose

Defines GitHub API fields used per dataset, ODCS contract guidelines, JSON Schema generation and runtime use, silver tables, and the `pr_compliance` / gold view schemas.

## Brief requirements covered

- "Predefine the input using `json-schema` to determine field types."
- Output DataFrame fields: `pr_number`, `pr_title`, `author`, `repository`, `merged_at`, `code_review_passed`, `status_checks_passed`, `is_compliant`.
- ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Transform)

## Decisions

- Why contracts: the GitHub docs are not always accurate, so validation must reflect what the API actually returns (Phase 0 is the evidence). Contracts give each dataset one definition of fields, types, enums and keys, and the transform enforces it on every run.
- ODCS **v3.2.0** YAML contracts are the single source of truth (`kind: DataContract`, `apiVersion: v3.2.0`).
- JSON Schema is generated with `datacontract export jsonschema`, committed under `src/github_compliance/contracts/jsonschema/`, and **loaded at runtime** by the transform. Evaluation logic lives in `src/shared/data_contract/`.
- Regenerate with `make contracts`. `make contracts-check` (wired into `make lint`) fails on drift between YAML and committed JSON.
- Contracts that are enforced at runtime: the seven bronze datasets transform reads (`pull_requests`, `reviews`, `pull_request_commits`, `commit_statuses`, `check_runs`, `branch_required_checks`, `extraction_errors`) and `silver_pr_compliance`.
- Not contracted: `repositories` (transform never reads it), silver child tables, and `quarantine` (produced by our own code; covered by unit tests).
- Contracts stay open (extra GitHub fields allowed). Unexpected enum values go to quarantine, not coerced.
- Timestamps are ODCS `timestamp` → JSON Schema `format: date-time`, enforced as RFC 3339 with timezone offset via `rfc3339-validator`.
- Primary keys are declared with `primaryKey: true` / `primaryKeyPosition` and enforced per batch by `ContractValidator.find_duplicates`.
- Draft from this field reference; reconcile with Phase 0 payloads ([06_SAMPLE_PULL.md](06_SAMPLE_PULL.md)).

## Specification

### Documentation consulted (API version 2026-03-10)

- [Pull requests](https://docs.github.com/en/rest/pulls/pulls?apiVersion=2026-03-10) (List, Get, List commits on a pull request)
- [Commits](https://docs.github.com/en/rest/commits/commits?apiVersion=2026-03-10) (Get a commit)
- [Pull request reviews](https://docs.github.com/en/rest/pulls/reviews?apiVersion=2026-03-10)
- [Check runs](https://docs.github.com/en/rest/checks/runs?apiVersion=2026-03-10) (List check runs for a Git reference)
- [Commit statuses](https://docs.github.com/en/rest/commits/statuses?apiVersion=2026-03-10) (Get the combined status)
- [Repositories](https://docs.github.com/en/rest/repos/repos?apiVersion=2026-03-10) (List organization repositories)
- Rate limits / pagination / best practices / versions: see [05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md)

### Fields we use, per dataset

**`repositories`** (list item is a `Minimal Repository`): `id`, `name`, `full_name`, `owner.login`, `fork`, `archived`, `disabled`, `private`, `default_branch`, `pushed_at`, `updated_at`. No runtime contract (not read by transform).

**`pull_requests`** (list item is a `Pull Request Simple`, not the full pull request):

- `id`, `number`, `state` (enum: `closed`), `title`, `created_at`, `updated_at`, `closed_at` (nullable), `merged_at` (nullable)
- `user` (nullable: `login`, `id`), `author_association`, `draft`
- `base.ref`, `base.sha`, `base.repo.name`, `base.repo.owner.login`; `head.ref`, `head.sha`, `head.repo` (documented as required, but a deleted fork makes it null in practice)
- Primary key (per run): `owner`, `repo`, `pr_number`
- Not present on the list item: `merged`, `merged_by`, `commits`, `additions`, `deletions`, `changed_files`. Merge status is therefore derived from `merged_at IS NOT NULL`.

**`reviews`** (`Pull Request Review`): `id`, `user` (nullable: `login`, `id`), `state` (`APPROVED`, `CHANGES_REQUESTED`, `COMMENTED`, `DISMISSED`, `PENDING`), `submitted_at` (optional; absent on pending reviews), `commit_id` (nullable), `author_association`, `is_copilot_code_review` (optional boolean). Primary key (per run): `owner`, `repo`, `pr_number`, `payload.id`.

**`pull_request_commits`** (`Commit`): `sha`, `commit.author` / `commit.committer`, `commit.message`, `author` / `committer` (object, empty object, or null). Primary key (per run): `owner`, `repo`, `pr_number`, `payload.sha`. Envelope `head_sha` is optional (array-child extract does not set it).

**`commit_statuses`** (combined status wrapper): `state`, `total_count`, `sha`, `statuses[]` with `id`, `context`, `state` (`error`, `failure`, `pending`, `success`), `description`, `target_url`, `created_at`, `updated_at`. No batch uniqueness check (items are nested; transform `_dedupe` handles exploded rows).

**`check_runs`** (wrapper `{ total_count, check_runs[] }`): per run `id`, `head_sha`, `name`, `status` (`queued`, `in_progress`, `completed`, `waiting`, `requested`, `pending`), `conclusion` (nullable: `success`, `failure`, `neutral`, `cancelled`, `skipped`, `timed_out`, `action_required`, `stale`), `started_at`, `completed_at`. No batch uniqueness check (same reason as statuses).

**`extraction_errors`**: envelope plus payload `{ url, status, method, message }` written by extract on non-retryable child 4xx.

### Cross-cutting notes for contracts

- **Versioning:** requests without `X-GitHub-Api-Version` default to `2022-11-28`. We pin `2026-03-10`. GitHub only adds fields within a version, so contracts must allow unknown extra fields.
- **Timestamps:** ISO 8601 / RFC 3339 with timezone (`Z` or numeric offset). Naive timestamps, date-only strings, and epoch integers fail.
- **Uniqueness:** bronze primary keys are checked per extract batch. Silver `pr_compliance` primary key is checked before Delta MERGE and fails the task on duplicates. Cross-run uniqueness is handled by Delta MERGE / gold Postgres PK, not by the bronze contract.
- Client behaviour (pagination, rate limits, redirects): [05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md).

### Contract guidelines

- Hand-write ODCS v3.2.0 YAML from this field reference plus Phase 0 discrepancies. Do not auto-generate from the full OpenAPI description.
- Mark nullability exactly as documented, plus the cases found in Phase 0 (`head.repo`, `{}` for commit `author`/`committer`, null `user`).
- Enumerations used by compliance rules are validated against the documented values; an unexpected value quarantines the PR as incomplete ([10_TRANSFORM.md](10_TRANSFORM.md)).
- Record every difference between the docs and the real payloads in `docs/evidence/sample_pull/DISCREPANCIES.md`.
- Generate JSON Schema: `make contracts` → `datacontract export jsonschema`; commit under `src/github_compliance/contracts/jsonschema/`; transform loads them at runtime.

### Silver tables

- `pull_requests`, `reviews`, `pull_request_commits`, `commit_statuses`, `check_runs`, `branch_required_checks`
- `pr_compliance` (merged PRs only; contracted)
- `quarantine` (contract failures / incomplete extractions; not contracted)

### Output table: `pr_compliance`

Columns required by the brief, plus keys and audit columns:

- `organization`, `repository`, `pr_number`, `pr_title`, `author`, `merged_at`
- `code_review_passed` (boolean)
- `status_checks_passed` (boolean)
- `is_compliant` (boolean, both of the above)
- `is_bot_author` (boolean)
- `approved_review_count`, `commit_count` (integers ≥ 0)
- `required_checks` (sorted string list of required contexts for the PR `base.ref`)
- `required_checks_source` (`ruleset` / `classic` / `both` / `none`)
- Audit columns ([07_STORAGE.md](07_STORAGE.md)); `processed_at` / partition columns are optional on the silver contract because they are applied around the merge
- Primary key: `organization`, `repository`, `pr_number`
- `pr_title` / `author` are required strings on silver (empty string when GitHub omits them) so gold `NOT NULL` upserts succeed

Brief-required names for the DataFrame / gold table must remain: `pr_number`, `pr_title`, `author`, `repository`, `merged_at`, `code_review_passed`, `status_checks_passed`, `is_compliant`.

### Silver output consistency (contract quality)

The **decision algorithm** (latest-per-reviewer reviews, required-check evaluation) lives in domain/transform ([10_TRANSFORM.md](10_TRANSFORM.md)). The `silver_pr_compliance` ODCS contract:

- Documents those scoring rules as `quality` entries (`type: text`)
- Enforces **output consistency** at write time via JSON Schema (`is_compliant` iff both flags; `code_review_passed` ⇒ `approved_review_count >= 1`; count floors)

`scripts/patch_contract_jsonschema.py` layers the consistency `allOf` rules after `datacontract export` (export cannot emit if/then). `make contracts` / `make contracts-check` both apply the patch.

### Gold views

Defined with the load schema ([11_LOAD.md](11_LOAD.md)):

- `gold.compliance_summary` - total PRs, compliant PRs, compliance rate
- `gold.violations_by_repository` - non-compliant PR count per repository, split by failure type

## Out of scope

- Re-implementing the full compliance decision algorithm inside ODCS SQL (domain/transform remains the engine; contracts document rules and check output consistency).
- Upsert implementation ([11_LOAD.md](11_LOAD.md)).
- Dataset-level freshness / row-count checks and live `datacontract test` against MinIO/Postgres.

## Verification

- `datacontract lint` passes on every contract.
- `make contracts-check` is clean.
- Generated JSON Schema is committed and used at runtime by transform.
- Phase 0 `DISCREPANCIES.md` and `docs/evidence/contract_replay_phase0.md` confirm nullability, enums, timestamps and uniqueness against real payloads.

## Open questions

- None remaining for contract scope after Phase 0 replay.
