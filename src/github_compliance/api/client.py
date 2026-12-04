"""GitHub REST API client extending the shared HTTP base."""

from __future__ import annotations

import httpx

from github_compliance.config import GitHubConfig
from shared.api.http_client import ClockFn, HttpClient, HttpResponse, SleepFn

# Stable name for callers/tests that expect a GitHub-specific response type.
GitHubResponse = HttpResponse


class GitHubClient(HttpClient):
    """HTTP client for every outbound GitHub REST call.

    Shared GitHub headers are defined in one place and applied to every request.
    Per-request headers may add or override those defaults for a single call.
    """

    def __init__(
        self,
        config: GitHubConfig,
        *,
        client: httpx.Client | None = None,
        sleep: SleepFn | None = None,
        clock: ClockFn | None = None,
    ) -> None:
        """Create a client bound to ``config``.

        Args:
            config: Validated GitHub settings including the bearer token.
            client: Optional pre-built ``httpx.Client`` (tests inject a mock transport).
            sleep: Callable used to wait; defaults to ``time.sleep``.
            clock: Callable returning the current UTC epoch seconds; defaults to
                ``time.time``.
        """
        super().__init__(
            base_url=config.base_url,
            rate_limit=config.rate_limit,
            transient_retry=config.transient_retry,
            client=client,
            sleep=sleep,
            clock=clock,
        )
        self._config = config

    def __enter__(self) -> GitHubClient:
        return self

    def shared_headers(self) -> dict[str, str]:
        """Return the default GitHub headers applied to every request."""
        return {
            "Authorization": f"Bearer {self._config.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": self._config.api_version,
            "User-Agent": self._config.user_agent,
        }
