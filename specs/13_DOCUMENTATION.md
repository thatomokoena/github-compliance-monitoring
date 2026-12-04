# 13 - Documentation and samples

## Purpose

Specifies deliverable documentation, sample exports, and Phase 5 verification.

## Brief requirements covered

- "Environment setup instructions." / "Logging format and alerting details." / "Sample output files." / "Proper README.md" / "Brief document explaining your approach."
- `AI_USAGE.md` (written by the author, not the agent).
- Assumptions documented.
- ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Documentation)

## Decisions

- `APPROACH.md` is the brief's approach document; it must repeat divergences and justify Pandas.
- `AGENTS.md` holds conventions for AI tools (brief asks to include such a context file if written).
- `make samples` exports `.json` and `.parquet` into `samples/` to mitigate the MinIO/NDJSON/Delta storage divergence.
- Agent must not write `AI_USAGE.md`.

## Specification

### README.md

Must include:

- Environment setup (compose, `.env`, `make up`, UI at http://localhost:8080)
- Architecture overview
- Logging format ([04_OBSERVABILITY.md](04_OBSERVABILITY.md))
- Alerting details, including Airflow 3.3.0 callback / Dag processor log caveat ([04_OBSERVABILITY.md](04_OBSERVABILITY.md))
- How to run backfills and the reprocess behaviours ([12_ORCHESTRATION.md](12_ORCHESTRATION.md))
- Bundle-version note for backfill vs clear/rerun ([12_ORCHESTRATION.md](12_ORCHESTRATION.md))
- Divergences from the brief ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md))
- Assumptions list ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md))

### APPROACH.md

- Explains design decisions.
- Repeats divergences with reasons ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md)).
- Justifies Pandas + `deltalake` over PySpark.
- References `docs/evidence/sample_pull/DISCREPANCIES.md`.

### AGENTS.md

- Conventions from [02_CODING_STANDARDS.md](02_CODING_STANDARDS.md) and the working agreement in [00_OVERVIEW.md](00_OVERVIEW.md).
- Points agents at `specs/` as the source of truth.

### Samples

- `make samples` exports sample `.json` and `.parquet` files into `samples/` for submission.
- Mitigates the storage divergence (MinIO / NDJSON / Delta vs local JSON/Parquet in the brief).

### AI_USAGE.md

- Written by the author only.
- Historical prompts under `prompts/` may be referenced from it.

### Evidence

- Verification runs for all phases logged under `docs/evidence/`.

## Out of scope

- Implementing the pipeline (other specs).
- Writing `AI_USAGE.md` via the agent.

## Verification (Phase 5)

- `README.md`, `APPROACH.md`, and `AGENTS.md` exist and cover the sections above.
- `make samples` output committed under `samples/`.
- Divergences and assumptions appear in both README and APPROACH.
- Evidence folder contains Phase 0–4 artefacts.

## Open questions

None.
