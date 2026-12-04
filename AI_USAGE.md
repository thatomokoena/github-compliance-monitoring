# AI usage

## Tools/models and roles

- **Harness:** Cursor
- **Model:** Auto (Optimized for: Balance)
- **Roles:** Prompt refiner, Specification writer, Phase 0 implementer (`GitHubClient`, sample pull)

## Where AI did the heavy lifting vs. where it was deliberately not used
### Where AI was used:
- Spec drafting from `REFINED_PROMPT.md` + `BRIEF.md`
- Phase 0 scaffold, `GitHubClient`, unit tests, and throwaway `scripts/sample_pull.py`
- Phased delivery: each phase built with a verification gate before the next
### Where AI was not deliberately used:
- Tech stack choices
- Project directory structure
- Data storage choices
    - Local MinIO approximates a production S3 setup: same S3 client, bucket layout and object keys, with endpoint and credentials as the only environment differences (not verified against AWS S3)
    - NDJSON for bronze layer
    - Delta tables for silver
- Data contracts for validation (docs are not always accurate; contracts must match the real API)
- Make as the single entry point for setup and common tasks

## 2–3 verbatim prompts, including one reframed

See `prompts/`. Started with `INITIAL_PROMPT.md` (mind dump) and refined the prompt by tasking an agent to read the `BRIEF.md`, compare it with the `INITIAL_PROMPT.md`, identify gaps, and ask clarification questions. Also added more context and guidance to `REFINED_PROMPT.md`, for example, API docs for GitHub and Airflow. From the `REFINED_PROMPT.md` + `BRIEF.md`, I tasked an agent to write specifications in `specs/`. I then reviewed the specifications, particularly the open questions sections, worked with an agent to address those, and updated the specifications. Some of the updates, reframes, and decision changes made from the open questions include:

- **Backfill window:** default changed from 30 days to 7 days (API budget; faster verification).
- **Airflow auth:** choose `SimpleAuthManager` with credentials from `.env` instead of the official quick-start `FabAuthManager`.
- **Scoring scope:** confirm merged PRs only (`merged_at` not null); closed-unmerged PRs stay in bronze/silver.
- **Status checks (initial):** treat all check runs and statuses on `head.sha` as required; a PR with zero checks fails; do not refine the rule via `statuses[].required` (that field is absent on live payloads).
- **Status checks (corrected after agent probes):** only the branch’s real required checks are scored. Those come from rulesets + classic branch protection on the PR’s target branch (`base.ref`), which are readable with pull access. An empty required list passes. Admin-only protection endpoints stay unused (they 403).
- **Layout reframe (shared vs pipeline):** initial scaffold nested `shared/` under `github_compliance/` per early specs. Corrected guidance: platform code (`HttpClient`, storage I/O, logging, alerting, contract engine, cross-pipeline Airflow defaults) lives in top-level `src/shared/`; each pipeline folder is self-contained (`api/` extension, `config/`, `dags/`, `orchestration` constants, `domain/`). Avoid a second nested `shared/` inside the pipeline—use concrete package names instead.

## What was rejected or corrected

- **httpx pagination bug:** passing `params={}` (or coercing missing params to `{}`) strips `?page=` from absolute `Link` next URLs and loops forever. Fixed by only sending `params` when the caller set them.
- **`statuses[].required`:** absent on live Home Assistant payloads (property missing, not null). That field cannot drive the rule; Phase 0 temporarily treated every check as required instead.
- **“Admin rights required” assumption:** later agent probes showed the real required list *is* readable without Administration permission (rulesets + classic protection). Admin `/protection` endpoints still 403. Treating every check on `head.sha` as required was therefore too strict (e.g. frontend PRs failed on optional checks). Corrected to the real required set; evidence under `docs/evidence/required_checks/`.
- **`check_runs[].pull_requests`:** empty for every sampled run, including non-fork PRs — parent keys on bronze envelopes are mandatory, not fork-only.
- **Check-run pagination:** with `per_page=100`, PRs with 37–54 check runs fit on one page; Link pagination was demonstrated with `per_page=30`.
- **OpenAPI `2026-03-10`:** exists in `github/rest-api-description`; use as a reference only, do not auto-generate contracts from the full schema.

## How it was verified

- Unit tests for pagination, rate-limit wait order, and header merging (`pytest`: 17 passed); `mypy --strict` and `ruff` clean.
- Live Phase 0 sample pull against `home-assistant/core` (fork head, bot author, >30 check runs); evidence under `docs/evidence/sample_pull/` (gitignored).
- PAT check: authenticated call returned `x-ratelimit-limit: 5000`.
- Phase gates: each phase logged under `docs/evidence/`; Phase 0 was a hard stop before locking bronze format and contracts.
- Reviewing GitHub API docs and Bruno test requests for PR/Commits APIs.
- **Required-checks correction (agent-assisted):** live probes compared admin endpoints (403), rulesets, classic protection, and GraphQL `isRequired` on ~20 recent PRs; REST matched GraphQL; old “all checks” vs new “required only” disagreed on 2/20 (frontend). Pipeline backfill then scored 112 merged PRs with real lists (ruleset / classic / both / none); empty required set passed as designed. Evidence: `docs/evidence/required_checks/`.
- TODO: Review DAGs, logs, and generated data at each processing stage.

## Context fed to the agent

- `prompts/`
- `specs/`
- `BRIEF.md`
- Phase 0: real API payloads and headers captured under `docs/evidence/sample_pull/`
