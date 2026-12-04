# Bonus report: extract performance

Phase 6 bonus work from [`specs/14_BONUS.md`](specs/14_BONUS.md): bounded concurrent API calls, transient 5xx/connection retry with exponential backoff, and conditional `ETag` / `If-None-Match` for the repository list.

## Hypothesis

A bounded worker pool (`max_workers=8`) for PR child fetches and branch-protection lookups reduces **extract wall-clock** on a fixed data interval versus serial extract (`max_workers=1`), without changing bronze correctness (`repos` / `prs` / rejected counts).

## Method

| Control | Value |
| --- | --- |
| Interval | `[2026-11-30T00:00:00+00:00, 2026-12-01T00:00:00+00:00)` |
| Scope | Extract only (no transform/load) |
| Runner | `airflow-scheduler` container (`python -m github_compliance.bench_extract`) |
| Serial | `github.concurrency.max_workers: 1` |
| Concurrent | `github.concurrency.max_workers: 8` |
| Primary metric | `wall_seconds` around `BronzeExtract.run` |

Harness writes **append-only** JSON under `docs/evidence/phase6_bench/`. Contaminated runs (rate-limit exhaustion) are kept and labelled; comparison uses the first clean pair.

## Results

| Condition | `max_workers` | `wall_seconds` | `api_calls` | `repos` | `prs` | `rejected` | remaining start→end | Contaminated |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| Serial baseline | 1 | **1177.0** | 1417 | 84 | 316 | 3 | 986 → 2949 | no |
| Concurrent (failed) | 8 | — | — | — | — | — | 2702 → 0 | **yes** (rate limit mid-run) |
| Concurrent treatment | 8 | **191.0** | 1414 | 84 | 316 | 3 | 5000 → 3587 | no |

Derived (clean pair):

- **Speedup:** `1177.0 / 191.0 ≈ 6.2×`
- **API throughput:** serial ≈ 1.2 calls/s; concurrent ≈ 7.4 calls/s

Evidence files:

- `docs/evidence/phase6_bench/serial_2026-12-04T14-05-47Z.json`
- `docs/evidence/phase6_bench/concurrent_2026-12-04T14-25-56Z_contaminated.json`
- `docs/evidence/phase6_bench/concurrent_2026-12-04T15-21-25Z.json`

## Correctness

On the clean pair, `repos=84`, `prs=316`, and `rejected=3` match. Line counts for bronze datasets match (repositories 123, reviews 1099, commits 900, statuses/check_runs 316, branch_required_checks 19, extraction_errors 3). `api_calls` differs by 3 (1417 vs 1414), consistent with probe/`rate_limit` and pagination noise, not a contract change.

## Other bonus items (not in the speedup claim)

- **Transient retry:** `HttpClient` retries 5xx, connect, and timeout errors with exponential backoff (`github.transient_retry`). Covered by unit tests in `tests/unit/api/test_github_client.py`.
- **Conditional requests:** repository list supports `If-None-Match` / HTTP 304; ETag persisted at `meta/repositories.etag` in the bronze bucket. Unit-tested 304 path; not included in the wall-clock A/B (a 304 would artificially shorten a second run).

## Conclusion

Bounded concurrency **improved extract wall-clock by about 6.2×** on this window (1177s → 191s) with matching PR/repo counts. The first concurrent attempt exhausted the primary rate limit and was discarded from the comparison but retained as evidence. Concurrent runs must start with a healthy remaining budget; secondary/primary limit waits can erase the gains.

## Pointers

- Spec: [`specs/14_BONUS.md`](specs/14_BONUS.md)
- Phase log: `docs/evidence/phase6_run.md`
- Raw benches: `docs/evidence/phase6_bench/`
