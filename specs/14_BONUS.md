# 14 - Bonus

## Purpose

Bonus work only after Phases 0–5 work end to end. Improves extract performance and resilience without changing the core contract of earlier specs.

## Brief requirements covered

- Bonus: "Concurrent API calls for performance."
- Bonus: "Retry logic with exponential backoff."
- ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Bonus)

## Decisions

- Core rate-limit handling stays in [05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md); this spec adds concurrency and non-rate-limit retries.
- Prefer a small bounded pool (GitHub recommends serial requests and caps concurrency at 100).
- Conditional requests are an optional third bonus item for stable endpoints.

## Specification

Only after Phases 0–5 are complete:

1. **Concurrent API calls**, using a small bounded pool, with the rate-limit logic shared across workers ([05_GITHUB_API_CLIENT.md](05_GITHUB_API_CLIENT.md)).
2. **Retry with exponential backoff** for transient errors (5xx, connection errors). Rate-limit 403/429 handling remains the core client behaviour and is not deferred to this bonus.
3. **Conditional requests** (`ETag` / `If-None-Match`) for stable endpoints such as the repository list. Note: sorting by `updated` reorders pages, so ETags on paged PR lists are unreliable; do not rely on them for the PR list.

## Out of scope

- Changing compliance rules, storage layout, or Dag schedule.
- Starting this work before the core pipeline is verified end to end.

## Verification

- Concurrent extract respects rate limits and secondary concurrency caps; evidence shows wall-clock improvement vs serial on a comparable window.
- Transient 5xx / connection failures retry with exponential backoff and eventually succeed or fail with a clear error.
- Conditional requests on the repository list return 304 where appropriate without counting against the primary limit (authorised).

## Open questions

- Pool size default (keep small; tune after measuring secondary rate-limit behaviour).
