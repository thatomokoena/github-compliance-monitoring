# 06 - Sample pull (Phase 0 hard gate)

## Purpose

Capture real GitHub API payloads before locking bronze storage or writing data contracts. This phase stops for human review.

## Brief requirements covered

- Verify against real API payloads (feeds `AI_USAGE.md` and contract design).
- Informs extract endpoints ([09_EXTRACT.md](09_EXTRACT.md)) and schemas ([08_SCHEMAS.md](08_SCHEMAS.md)).

## Decisions

- Build a minimal `GitHubClient` first ([05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md)).
- Pull from `home-assistant/core` only for the sample.
- Why: the GitHub docs are a starting point and are not always accurate, so the sample is what the contracts are checked against. Before the pull, review the PR and commit API docs (list PRs, list PR commits, reviews, statuses, check runs, repositories). Get a commit is not called, because the PR commits list already returns the SHAs and author data we need.
- Verify the personal access token first (`GITHUB_TOKEN`): a call to `GET /orgs/home-assistant/repos` must return 200 and `x-ratelimit-limit: 5000`. If it does not, stop; nothing else in this phase is valid without a working token.
- Save unmodified responses plus headers, then draft NDJSON envelopes for comparison.
- Hard stop until review is complete: do not lock bronze format or write contracts before then.

## Specification

1. Build the minimal `GitHubClient` (interceptor, pagination, rate limit reading) per [05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md).
2. Write a throwaway script that pulls 2-3 merged PRs from `home-assistant/core` across every extract endpoint ([09_EXTRACT.md](09_EXTRACT.md)):
   - repositories list
   - pull requests list
   - reviews
   - pull request commits
   - combined status
   - check runs
3. Save each response **unmodified** to `docs/evidence/sample_pull/<dataset>/`, together with the response headers (`Link`, `X-RateLimit-*`) in a separate file.
4. Also write a draft NDJSON bronze file per dataset in the working envelope shape ([07_STORAGE.md](07_STORAGE.md)) next to the raw responses, so they can be compared side by side. List which parent keys each dataset needs and why.
5. Compare the real payloads with the field reference in [08_SCHEMAS.md](08_SCHEMAS.md) and write `docs/evidence/sample_pull/DISCREPANCIES.md`. Cover:
   - nullable or missing fields
   - undocumented fields
   - review `state` values and casing
   - whether `statuses[].required` is populated
   - the pagination headers actually returned
6. Sample variety requirements (include at least):
   - one PR that has a fork head
   - one with a bot author
   - one with more than 30 check runs so pagination is exercised
7. Check whether the official OpenAPI description (`github/rest-api-description`) has a `2026-03-10` file, and if it does, say whether it should be used to generate or validate the contracts.
8. **Stop.** The author reviews the payloads, the discrepancies and the draft envelopes before locking the bronze format and writing the contracts.

## Out of scope

- Final ODCS contracts (after review; [08_SCHEMAS.md](08_SCHEMAS.md)).
- Full extract DAG task ([09_EXTRACT.md](09_EXTRACT.md)).
- Committing production pipeline code for bronze writers beyond the throwaway script and drafts.

## Verification

- All six datasets have raw response files and header files under `docs/evidence/sample_pull/`.
- Draft `.ndjson` envelopes exist per dataset with a parent-key rationale list.
- `DISCREPANCIES.md` is written and references the OpenAPI check outcome.
- No bronze format or contracts are locked until review feedback is received.

## Open questions

- Resolved only after human review of the sample pull artefacts.
