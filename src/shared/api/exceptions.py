"""Typed exceptions raised by :class:`~shared.api.http_client.HttpClient`."""

from __future__ import annotations


class HttpAPIError(Exception):
    """Base error for failed HTTP API requests."""

    def __init__(
        self,
        message: str,
        *,
        method: str,
        url: str,
        status_code: int | None = None,
        rate_limit_remaining: int | None = None,
    ) -> None:
        super().__init__(message)
        self.method = method
        self.url = url
        self.status_code = status_code
        self.rate_limit_remaining = rate_limit_remaining


class NotFoundError(HttpAPIError):
    """Raised when the API returns HTTP 404 (missing resource or no access)."""


class RateLimitExhausted(HttpAPIError):
    """Raised when rate-limit waits are exhausted without a successful response."""
