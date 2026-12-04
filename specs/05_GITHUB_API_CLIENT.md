# 05 - GitHub API client

## Purpose

Specifies the shared `GitHubClient` used for every GitHub request (Phase 0 sample pull and Phase 2 extract).

## Brief requirements covered

- "Handle GitHub API pagination (PR list greater than 10,000 results)."
- "Respect API rate limits (`X-RateLimit-Remaining` headers)."
- "Use Python type hints." / "Implement error handling and logging."
- ([01_BRIEF_ALIGNMENT.md](01_BRIEF_ALIGNMENT.md) checklist: Extract)

Cross-cutting API behaviour also summarised in [08_SCHEMAS.md](08_SCHEMAS.md).

## Decisions

- Base HTTP behaviour in `src/shared/api/` (`HttpClient`); GitHub-specific client in `src/github_compliance/api/` (`GitHubClient`).
- Interceptor pattern: shared headers in one place; per-request headers can add or override.
- Following rate-limit instructions is **core** behaviour. General retry/backoff for other transient errors (5xx, connection errors) is the bonus ([14_BONUS.md](14_BONUS.md)).
- API version `2026-03-10` pinned in config and sent on every request.
- Token from `GITHUB_TOKEN`; fail fast if missing.

## Specification

### Class location

`GitHubClient` in `src/github_compliance/api/` (extends `shared.api.HttpClient`), used for every GitHub request.

### Interceptor and headers

Shared headers are defined in one place and applied to every request:

- `Authorization: Bearer <token>`
- `Accept: application/vnd.github+json`
- `X-GitHub-Api-Version: 2026-03-10` (value from config, not a code literal scattered around)
- `User-Agent`

Individual calls can add or override headers for that request only.

### Pagination

- Follow the `Link` header (`rel="next"`) rather than computing page numbers; must handle result sets larger than 10,000.
- For wrapper responses (`check_runs`, combined status), paginate over the array inside the object.
- Always pass `per_page=100` at call sites (documented maximum; default is 30). Values above the maximum are silently clamped by GitHub.

### Rate limits

- Read the `x-ratelimit-*` headers (header names are case-insensitive): `x-ratelimit-limit`, `x-ratelimit-remaining`, `x-ratelimit-used`, `x-ratelimit-reset` (UTC epoch seconds), `x-ratelimit-resource`.
- Header values can vary slightly between responses; use them for pacing, not exact accounting.
- Authenticated limit is 5,000 requests per hour.
- When the budget is exhausted, wait until `x-ratelimit-reset`.
- On 403/429 follow the documented order:
  1. `retry-after` if present — wait that many seconds
  2. else if `x-ratelimit-remaining` is `0` — wait until `x-ratelimit-reset`
  3. else wait at least 60 seconds with exponentially increasing waits and a fixed maximum number of retries, then raise
- Secondary limit: at most 100 concurrent requests. Prefer serial requests in the core path; bonus concurrency uses a small bounded pool ([14_BONUS.md](14_BONUS.md)).

### Redirects and errors

- Follow 301/302/307 responses.
- A 404 can also mean "no access" for some resources.
- Typed exceptions; log every failed request with method, URL, status and remaining rate limit ([04_OBSERVABILITY.md](04_OBSERVABILITY.md)).

### Authentication

- The token comes from `GITHUB_TOKEN` (a fine-grained PAT with public read-only access).
- It is required; fail fast at startup if it is missing.

### Docs consulted (rate limits / pagination / best practices / versions)

- [Rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api?apiVersion=2026-03-10)
- [Pagination](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api?apiVersion=2026-03-10)
- [Best practices](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api?apiVersion=2026-03-10)
- [API versions](https://docs.github.com/en/rest/about-the-rest-api/api-versions?apiVersion=2026-03-10)

## Out of scope

- Concurrent request pools (bonus).
- Retry for non-rate-limit transient errors (bonus).
- Conditional requests / ETag (bonus).
- Endpoint-specific extract logic ([09_EXTRACT.md](09_EXTRACT.md)).

## Verification

- Unit tests for pagination (`Link` following), rate-limit wait order, and header merging (shared + per-request).
- Phase 0 sample pull exercises the client against the live API ([06_SAMPLE_PULL.md](06_SAMPLE_PULL.md)).

## Open questions

None for the client itself; endpoint field discrepancies are handled in Phase 0.
