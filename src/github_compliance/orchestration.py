"""Dag schedule constants for the github_compliance pipeline."""

from __future__ import annotations

from shared.orchestration import DEFAULT_DATA_INTERVAL

DAG_ID = "github_compliance"
CRON_EXPRESSION = "0 0 * * *"
CRON_TIMEZONE = "UTC"
DATA_INTERVAL = DEFAULT_DATA_INTERVAL
DAG_TAGS = ("github", "compliance")
