"""Unit tests for GitHubClient pagination, rate limits and header merging."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from github_compliance.api import GitHubAPIError, GitHubClient, NotFoundError, RateLimitExhausted
from github_compliance.config import ConcurrencyConfig, GitHubConfig, RateLimitConfig
from shared.api.http_client import parse_next_link


def _config(**overrides: Any) -> GitHubConfig:
    rate = RateLimitConfig(max_retries=3, min_backoff_seconds=60)
    transient = RateLimitConfig(max_retries=3, min_backoff_seconds=1)
    values: dict[str, Any] = {
        "base_url": "https://api.github.com",
        "api_version": "2026-03-10",
        "user_agent": "github-compliance-test/0.1",
        "per_page": 100,
        "organization": "home-assistant",
        "token": "test-token",
        "rate_limit": rate,
        "transient_retry": transient,
        "concurrency": ConcurrencyConfig(max_workers=4),
    }
    values.update(overrides)
    return GitHubConfig(**values)


def _client(
    handler: httpx.MockTransport | httpx.ASGITransport | Any,
    *,
    sleeps: list[float] | None = None,
    clock: float = 1_700_000_000.0,
    config: GitHubConfig | None = None,
) -> GitHubClient:
    recorded = sleeps if sleeps is not None else []

    def sleep(seconds: float) -> None:
        recorded.append(seconds)

    transport = (
        handler if isinstance(handler, httpx.BaseTransport) else httpx.MockTransport(handler)
    )
    http_client = httpx.Client(
        transport=transport,
        base_url="https://api.github.com",
        follow_redirects=True,
    )
    return GitHubClient(
        config or _config(),
        client=http_client,
        sleep=sleep,
        clock=lambda: clock,
    )


class TestParseNextLink:
    def test_extracts_next_url(self) -> None:
        link = (
            '<https://api.github.com/resource?page=2>; rel="next", '
            '<https://api.github.com/resource?page=5>; rel="last"'
        )
        assert parse_next_link(link) == "https://api.github.com/resource?page=2"

    def test_returns_none_when_missing(self) -> None:
        assert parse_next_link(None) is None
        assert parse_next_link('<https://api.github.com/resource?page=1>; rel="prev"') is None


class TestHeaderMerging:
    def test_shared_headers(self) -> None:
        client = _client(lambda request: httpx.Response(200, json=[]))
        headers = client.shared_headers()
        assert headers["Authorization"] == "Bearer test-token"
        assert headers["Accept"] == "application/vnd.github+json"
        assert headers["X-GitHub-Api-Version"] == "2026-03-10"
        assert headers["User-Agent"] == "github-compliance-test/0.1"
        client.close()

    def test_per_request_overrides_shared(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update({k: v for k, v in request.headers.items()})
            return httpx.Response(200, json=[])

        client = _client(handler)
        client.get("/repos", headers={"Accept": "application/json", "X-Custom": "1"})
        assert seen["accept"] == "application/json"
        assert seen["x-custom"] == "1"
        assert seen["authorization"] == "Bearer test-token"
        assert seen["x-github-api-version"] == "2026-03-10"
        client.close()


class TestPagination:
    def test_follows_link_header(self) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            if "page=2" in str(request.url):
                return httpx.Response(
                    200,
                    json=[{"id": 2}],
                    headers={"X-RateLimit-Remaining": "4999"},
                )
            return httpx.Response(
                200,
                json=[{"id": 1}],
                headers={
                    "Link": '<https://api.github.com/orgs/home-assistant/repos?page=2>; rel="next"',
                    "X-RateLimit-Remaining": "5000",
                },
            )

        client = _client(handler)
        items = list(client.paginate("/orgs/home-assistant/repos", params={"per_page": 100}))
        assert [item["id"] for item in items] == [1, 2]
        assert len(calls) == 2
        assert "per_page=100" in calls[0]
        client.close()

    def test_wrapper_items_key_pagination(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if "page=2" in str(request.url):
                return httpx.Response(
                    200,
                    json={"total_count": 2, "check_runs": [{"id": 20, "name": "b"}]},
                )
            return httpx.Response(
                200,
                json={"total_count": 2, "check_runs": [{"id": 10, "name": "a"}]},
                headers={
                    "Link": (
                        "<https://api.github.com/repos/o/r/commits/sha/check-runs?page=2>; "
                        'rel="next"'
                    )
                },
            )

        client = _client(handler)
        items = list(
            client.paginate(
                "/repos/o/r/commits/sha/check-runs",
                items_key="check_runs",
            )
        )
        assert [item["id"] for item in items] == [10, 20]
        client.close()

    def test_paginated_pages_preserves_wrapper(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"state": "success", "total_count": 0, "statuses": [], "sha": "abc"},
            )

        client = _client(handler)
        pages = list(client.get_paginated_pages("/repos/o/r/commits/abc/status"))
        assert len(pages) == 1
        assert pages[0].body["total_count"] == 0
        assert pages[0].body["statuses"] == []
        client.close()


class TestRateLimits:
    def test_retry_after_takes_precedence(self) -> None:
        sleeps: list[float] = []
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(
                    429,
                    json={"message": "rate limited"},
                    headers={
                        "Retry-After": "12",
                        "X-RateLimit-Remaining": "0",
                        "X-RateLimit-Reset": "1700000100",
                    },
                )
            return httpx.Response(200, json=[])

        client = _client(handler, sleeps=sleeps, clock=1_700_000_000.0)
        response = client.get("/rate")
        assert response.status_code == 200
        assert sleeps == [12.0]
        client.close()

    def test_waits_until_reset_when_remaining_zero(self) -> None:
        sleeps: list[float] = []
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                return httpx.Response(
                    403,
                    json={"message": "API rate limit exceeded"},
                    headers={
                        "X-RateLimit-Remaining": "0",
                        "X-RateLimit-Reset": "1700000090",
                    },
                )
            return httpx.Response(200, json=[])

        client = _client(handler, sleeps=sleeps, clock=1_700_000_000.0)
        client.get("/rate")
        assert sleeps == [90.0]
        client.close()

    def test_exponential_backoff_when_no_retry_after_or_reset_budget(self) -> None:
        sleeps: list[float] = []
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] <= 2:
                return httpx.Response(
                    403,
                    json={"message": "secondary rate limit"},
                    headers={"X-RateLimit-Remaining": "40"},
                )
            return httpx.Response(200, json=[])

        client = _client(handler, sleeps=sleeps)
        client.get("/rate")
        assert sleeps == [60.0, 120.0]
        client.close()

    def test_raises_after_max_retries(self) -> None:
        sleeps: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                429,
                json={"message": "rate limited"},
                headers={"Retry-After": "1", "X-RateLimit-Remaining": "0"},
            )

        client = _client(
            handler,
            sleeps=sleeps,
            config=_config(rate_limit=RateLimitConfig(max_retries=2, min_backoff_seconds=60)),
        )
        with pytest.raises(RateLimitExhausted):
            client.get("/rate")
        assert len(sleeps) == 2
        client.close()

    def test_waits_when_remaining_zero_on_success(self) -> None:
        sleeps: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=[],
                headers={
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": "1700000030",
                },
            )

        client = _client(handler, sleeps=sleeps, clock=1_700_000_000.0)
        client.get("/last")
        assert sleeps == [30.0]
        client.close()


class TestErrors:
    def test_404_raises_not_found(self) -> None:
        client = _client(lambda request: httpx.Response(404, json={"message": "Not Found"}))
        with pytest.raises(NotFoundError) as exc:
            client.get("/missing")
        assert exc.value.status_code == 404
        client.close()

    def test_500_raises_api_error_when_retries_disabled(self) -> None:
        client = _client(
            lambda request: httpx.Response(500, json={"message": "boom"}),
            config=_config(
                transient_retry=RateLimitConfig(max_retries=0, min_backoff_seconds=1)
            ),
        )
        with pytest.raises(GitHubAPIError) as exc:
            client.get("/boom")
        assert exc.value.status_code == 500
        client.close()

    def test_500_retries_then_succeeds(self) -> None:
        sleeps: list[float] = []
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] <= 2:
                return httpx.Response(503, json={"message": "unavailable"})
            return httpx.Response(200, json={"ok": True})

        client = _client(handler, sleeps=sleeps)
        response = client.get("/flaky")
        assert response.status_code == 200
        assert calls["n"] == 3
        assert sleeps == [1.0, 2.0]
        client.close()

    def test_304_conditional_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers.get("If-None-Match") == '"abc"'
            return httpx.Response(304, headers={"ETag": '"abc"'})

        client = _client(handler)
        response = client.get("/repos", etag='"abc"')
        assert response.status_code == 304
        assert response.body is None
        client.close()
