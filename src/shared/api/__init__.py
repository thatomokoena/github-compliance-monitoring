"""Shared HTTP API client primitives."""

from shared.api.exceptions import HttpAPIError, NotFoundError, RateLimitExhausted
from shared.api.http_client import (
    HttpClient,
    HttpResponse,
    RateLimitInfo,
    parse_next_link,
    parse_rate_limit,
)

__all__ = [
    "HttpAPIError",
    "HttpClient",
    "HttpResponse",
    "NotFoundError",
    "RateLimitExhausted",
    "RateLimitInfo",
    "parse_next_link",
    "parse_rate_limit",
]
