"""Base HTTP client with pagination and rate-limit handling."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator, Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any

import httpx

from shared.api.exceptions import HttpAPIError, NotFoundError, RateLimitExhausted
from shared.config import RateLimitConfig

logger = logging.getLogger(__name__)

SleepFn = Callable[[float], None]
ClockFn = Callable[[], float]

JsonValue = Any


@dataclass(frozen=True)
class RateLimitInfo:
    """Parsed ``x-ratelimit-*`` response headers."""

    limit: int | None
    remaining: int | None
    used: int | None
    reset: int | None
    resource: str | None


@dataclass(frozen=True)
class HttpResponse:
    """Body and metadata from a single HTTP API response."""

    status_code: int
    body: JsonValue
    headers: Mapping[str, str]
    rate_limit: RateLimitInfo
    url: str


def header_get(headers: Mapping[str, str], name: str) -> str | None:
    """Return a header value using a case-insensitive name match."""
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def _parse_int_header(headers: Mapping[str, str], name: str) -> int | None:
    raw = header_get(headers, name)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def parse_rate_limit(headers: Mapping[str, str]) -> RateLimitInfo:
    """Parse rate-limit headers from a response (names are case-insensitive)."""
    return RateLimitInfo(
        limit=_parse_int_header(headers, "x-ratelimit-limit"),
        remaining=_parse_int_header(headers, "x-ratelimit-remaining"),
        used=_parse_int_header(headers, "x-ratelimit-used"),
        reset=_parse_int_header(headers, "x-ratelimit-reset"),
        resource=header_get(headers, "x-ratelimit-resource"),
    )


def parse_next_link(link_header: str | None) -> str | None:
    """Return the URL from ``rel="next"`` in a ``Link`` header, if any."""
    if not link_header:
        return None
    for part in link_header.split(","):
        section = part.strip()
        if not section:
            continue
        if 'rel="next"' not in section and "rel='next'" not in section:
            continue
        start = section.find("<")
        end = section.find(">")
        if start != -1 and end != -1 and end > start:
            return section[start + 1 : end]
    return None


class HttpClient:
    """HTTP client with shared headers, Link pagination, and rate-limit waits.

    Subclasses override :meth:`shared_headers` (and optionally
    :meth:`next_page_url`) for source-specific behaviour.
    """

    def __init__(
        self,
        *,
        base_url: str,
        rate_limit: RateLimitConfig,
        transient_retry: RateLimitConfig | None = None,
        client: httpx.Client | None = None,
        sleep: SleepFn | None = None,
        clock: ClockFn | None = None,
    ) -> None:
        """Create a client bound to ``base_url`` and ``rate_limit`` policy.

        Args:
            base_url: Default host for relative request paths.
            rate_limit: Max waits and minimum backoff for 403/429 responses.
            transient_retry: Max retries and backoff for 5xx / connection errors.
                When omitted, transient retries are disabled (``max_retries=0``).
            client: Optional pre-built ``httpx.Client`` (tests inject a mock transport).
            sleep: Callable used to wait; defaults to ``time.sleep``.
            clock: Callable returning the current UTC epoch seconds; defaults to
                ``time.time``.
        """
        self._base_url = base_url
        self._rate_limit = rate_limit
        self._transient_retry = transient_retry or RateLimitConfig(
            max_retries=0, min_backoff_seconds=1
        )
        self._sleep: SleepFn = sleep if sleep is not None else time.sleep
        self._clock: ClockFn = clock if clock is not None else time.time
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=base_url,
            follow_redirects=True,
            timeout=httpx.Timeout(60.0),
        )
        self._request_count = 0
        self._lock = threading.RLock()

    @property
    def request_count(self) -> int:
        """Number of HTTP requests issued by this client instance."""
        with self._lock:
            return self._request_count

    def close(self) -> None:
        """Close the underlying HTTP client when this instance owns it."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def shared_headers(self) -> dict[str, str]:
        """Return the default headers applied to every request.

        Subclasses override this to inject auth and source-specific headers.
        """
        return {}

    def next_page_url(self, headers: Mapping[str, str]) -> str | None:
        """Return the next page URL from response headers, if any."""
        return parse_next_link(header_get(headers, "link"))

    def merge_headers(
        self,
        per_request: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Merge shared headers with optional per-request overrides.

        Args:
            per_request: Headers that add to or override the shared set.

        Returns:
            The merged header dictionary.
        """
        headers = self.shared_headers()
        if per_request:
            headers.update(dict(per_request))
        return headers

    def get(
        self,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        etag: str | None = None,
    ) -> HttpResponse:
        """Perform a GET request with rate-limit and transient-error handling.

        Args:
            path: Absolute URL or path relative to ``base_url``.
            params: Optional query parameters.
            headers: Optional per-request header overrides.
            etag: Optional value for ``If-None-Match`` (conditional request).

        Returns:
            Parsed response body and rate-limit metadata. HTTP 304 is returned as
            a successful response with ``body=None``.

        Raises:
            NotFoundError: On HTTP 404.
            RateLimitExhausted: When rate-limit waits are exhausted.
            HttpAPIError: On other non-success responses (after transient retries).
        """
        url = path if path.startswith("http://") or path.startswith("https://") else path
        # Keep None as None. An empty dict passed to httpx clears query strings on
        # absolute Link next URLs (e.g. ?page=2).
        query: Mapping[str, str | int] | None = dict(params) if params is not None else None
        request_headers: dict[str, str] = dict(headers) if headers else {}
        if etag is not None and etag.strip():
            request_headers["If-None-Match"] = etag.strip()

        rate_attempt = 0
        transient_attempt = 0
        while True:
            try:
                response = self._send(
                    "GET",
                    url,
                    params=query,
                    headers=request_headers or None,
                )
            except (httpx.ConnectError, httpx.TimeoutException) as exc:
                transient_attempt += 1
                if transient_attempt > self._transient_retry.max_retries:
                    raise HttpAPIError(
                        f"GET {url} failed after transient retries: {exc}",
                        method="GET",
                        url=url,
                        status_code=None,
                        rate_limit_remaining=None,
                    ) from exc
                wait_seconds = float(
                    self._transient_retry.min_backoff_seconds * (2 ** (transient_attempt - 1))
                )
                logger.warning(
                    "Transient connection error on GET %s wait_seconds=%.1f attempt=%s",
                    url,
                    wait_seconds,
                    transient_attempt,
                    extra={
                        "event": "api.transient_retry",
                        "attempt": transient_attempt,
                        "wait_seconds": wait_seconds,
                    },
                )
                self._sleep(wait_seconds)
                continue

            if response.status_code == 304:
                return response
            if response.status_code == 404:
                self._log_failure("GET", response.url, response.status_code, response.rate_limit)
                raise NotFoundError(
                    f"GET {response.url} returned 404",
                    method="GET",
                    url=response.url,
                    status_code=404,
                    rate_limit_remaining=response.rate_limit.remaining,
                )
            if response.status_code in (403, 429):
                rate_attempt += 1
                if rate_attempt > self._rate_limit.max_retries:
                    self._log_failure(
                        "GET", response.url, response.status_code, response.rate_limit
                    )
                    raise RateLimitExhausted(
                        f"Rate limit exhausted after {self._rate_limit.max_retries} waits",
                        method="GET",
                        url=response.url,
                        status_code=response.status_code,
                        rate_limit_remaining=response.rate_limit.remaining,
                    )
                wait_seconds = self._wait_seconds_for_rate_limit(
                    response.headers,
                    response.rate_limit,
                    attempt=rate_attempt,
                )
                logger.warning(
                    "Rate limited on GET %s status=%s wait_seconds=%.1f attempt=%s",
                    response.url,
                    response.status_code,
                    wait_seconds,
                    rate_attempt,
                    extra={
                        "event": "api.rate_limited",
                        "status_code": response.status_code,
                        "wait_seconds": wait_seconds,
                        "attempt": rate_attempt,
                    },
                )
                self._sleep(wait_seconds)
                continue
            if response.status_code >= 500:
                transient_attempt += 1
                if transient_attempt > self._transient_retry.max_retries:
                    self._log_failure(
                        "GET", response.url, response.status_code, response.rate_limit
                    )
                    raise HttpAPIError(
                        f"GET {response.url} returned {response.status_code}",
                        method="GET",
                        url=response.url,
                        status_code=response.status_code,
                        rate_limit_remaining=response.rate_limit.remaining,
                    )
                wait_seconds = float(
                    self._transient_retry.min_backoff_seconds * (2 ** (transient_attempt - 1))
                )
                logger.warning(
                    "Transient 5xx on GET %s status=%s wait_seconds=%.1f attempt=%s",
                    response.url,
                    response.status_code,
                    wait_seconds,
                    transient_attempt,
                    extra={
                        "event": "api.transient_retry",
                        "status_code": response.status_code,
                        "attempt": transient_attempt,
                        "wait_seconds": wait_seconds,
                    },
                )
                self._sleep(wait_seconds)
                continue
            if response.status_code >= 400:
                self._log_failure("GET", response.url, response.status_code, response.rate_limit)
                raise HttpAPIError(
                    f"GET {response.url} returned {response.status_code}",
                    method="GET",
                    url=response.url,
                    status_code=response.status_code,
                    rate_limit_remaining=response.rate_limit.remaining,
                )
            if response.rate_limit.remaining == 0 and response.rate_limit.reset is not None:
                wait_seconds = max(0.0, float(response.rate_limit.reset) - self._clock())
                if wait_seconds > 0:
                    logger.info(
                        "Rate-limit budget exhausted; waiting %.1fs until reset",
                        wait_seconds,
                        extra={"event": "api.rate_limit_wait", "wait_seconds": wait_seconds},
                    )
                    self._sleep(wait_seconds)
            return response

    def paginate(
        self,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        items_key: str | None = None,
    ) -> Iterator[JsonValue]:
        """Yield items across pages by following ``Link: rel="next"``.

        Args:
            path: Absolute URL or path relative to ``base_url``.
            params: Optional query parameters for the first request.
            headers: Optional per-request header overrides.
            items_key: When set, each page body is treated as a wrapper object and
                items are taken from ``body[items_key]``. When ``None``, the body
                itself must be a JSON array.

        Yields:
            Individual items from each page (array elements or wrapper items).
        """
        query: MutableMapping[str, str | int] | None = dict(params) if params is not None else None
        next_url: str | None = path
        first = True
        while next_url is not None:
            response = self.get(
                next_url,
                params=query if first else None,
                headers=headers,
            )
            first = False
            body = response.body
            if items_key is not None:
                if not isinstance(body, Mapping):
                    raise HttpAPIError(
                        f"Expected object wrapper with key '{items_key}'",
                        method="GET",
                        url=response.url,
                        status_code=response.status_code,
                        rate_limit_remaining=response.rate_limit.remaining,
                    )
                items = body.get(items_key)
                if not isinstance(items, list):
                    raise HttpAPIError(
                        f"Wrapper key '{items_key}' is not a list",
                        method="GET",
                        url=response.url,
                        status_code=response.status_code,
                        rate_limit_remaining=response.rate_limit.remaining,
                    )
                yield from items
            else:
                if not isinstance(body, list):
                    raise HttpAPIError(
                        "Expected a JSON array page body",
                        method="GET",
                        url=response.url,
                        status_code=response.status_code,
                        rate_limit_remaining=response.rate_limit.remaining,
                    )
                yield from body
            next_url = self.next_page_url(response.headers)
            query = None

    def get_paginated_pages(
        self,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Iterator[HttpResponse]:
        """Yield full page responses following ``Link: rel="next"``.

        Used for wrapper endpoints where the whole page object must be preserved.
        """
        query: MutableMapping[str, str | int] | None = dict(params) if params is not None else None
        next_url: str | None = path
        first = True
        while next_url is not None:
            response = self.get(
                next_url,
                params=query if first else None,
                headers=headers,
            )
            first = False
            yield response
            next_url = self.next_page_url(response.headers)
            query = None

    def _send(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str | int] | None,
        headers: Mapping[str, str] | None,
    ) -> HttpResponse:
        merged = self.merge_headers(headers)
        with self._lock:
            self._request_count += 1
        # Only pass params when set. httpx treats params=None as an empty query
        # string and would strip ?page=… from absolute Link next URLs.
        # Request I/O stays outside the lock so workers can overlap on the wire;
        # httpx.Client is thread-safe for concurrent requests.
        request_kwargs: dict[str, Any] = {"headers": merged}
        if params is not None:
            request_kwargs["params"] = params
        raw = self._client.request(method, url, **request_kwargs)
        header_map = {k: v for k, v in raw.headers.items()}
        rate_limit = parse_rate_limit(header_map)
        try:
            body: JsonValue = raw.json() if raw.content else None
        except ValueError as exc:
            raise HttpAPIError(
                f"{method} {str(raw.url)} returned non-JSON body",
                method=method,
                url=str(raw.url),
                status_code=raw.status_code,
                rate_limit_remaining=rate_limit.remaining,
            ) from exc
        return HttpResponse(
            status_code=raw.status_code,
            body=body,
            headers=header_map,
            rate_limit=rate_limit,
            url=str(raw.url),
        )

    def _wait_seconds_for_rate_limit(
        self,
        headers: Mapping[str, str],
        rate_limit: RateLimitInfo,
        *,
        attempt: int,
    ) -> float:
        """Compute wait time using Retry-After, then reset, then exponential backoff."""
        retry_after = header_get(headers, "retry-after")
        if retry_after is not None and retry_after != "":
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass
        if rate_limit.remaining == 0 and rate_limit.reset is not None:
            return max(0.0, float(rate_limit.reset) - self._clock())
        backoff = self._rate_limit.min_backoff_seconds * (2 ** (attempt - 1))
        return float(backoff)

    def _log_failure(
        self,
        method: str,
        url: str,
        status_code: int,
        rate_limit: RateLimitInfo,
    ) -> None:
        logger.error(
            "HTTP request failed method=%s url=%s status=%s remaining=%s",
            method,
            url,
            status_code,
            rate_limit.remaining,
            extra={
                "event": "api.request_failed",
                "method": method,
                "url": url,
                "status_code": status_code,
                "rate_limit_remaining": rate_limit.remaining,
            },
        )
