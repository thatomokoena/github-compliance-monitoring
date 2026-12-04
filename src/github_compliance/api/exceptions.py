"""GitHub-facing aliases for shared HTTP API exceptions."""

from __future__ import annotations

from shared.api.exceptions import HttpAPIError, NotFoundError, RateLimitExhausted

GitHubAPIError = HttpAPIError

__all__ = [
    "GitHubAPIError",
    "HttpAPIError",
    "NotFoundError",
    "RateLimitExhausted",
]
