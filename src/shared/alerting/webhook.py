"""Slack-compatible webhook sender."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


def send_slack_webhook(url: str, payload: dict[str, Any]) -> None:
    """POST a Slack-compatible JSON payload to ``url``.

    Args:
        url: Incoming webhook URL.
        payload: JSON-serialisable body (typically ``{"text": "..."}``).

    Raises:
        urllib.error.URLError: If the HTTP request fails.
    """
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status = getattr(response, "status", None) or response.getcode()
            logger.info(
                "Webhook delivered status=%s",
                status,
                extra={"event": "alert.webhook_sent", "status_code": status},
            )
    except urllib.error.URLError:
        logger.exception(
            "Webhook delivery failed",
            extra={"event": "alert.webhook_failed"},
        )
        raise
