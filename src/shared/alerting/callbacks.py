"""Airflow task failure callback shared across pipelines."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from shared.alerting.webhook import send_slack_webhook
from shared.config import ConfigError

logger = logging.getLogger(__name__)


def _webhook_settings(environ: Mapping[str, str]) -> tuple[bool, str | None]:
    """Return ``(enabled, url)`` from pipeline config + env.

    Raises:
        ConfigError: When config is invalid, or webhook is enabled without a URL.
    """
    raw_path = environ.get("PIPELINE_CONFIG_PATH")
    if raw_path is None or not raw_path.strip():
        raise ConfigError("PIPELINE_CONFIG_PATH is required and must be a non-empty string")
    config_path = Path(raw_path)
    if not config_path.is_file():
        raise ConfigError(f"Config file not found: {config_path}")

    with config_path.open(encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, Mapping):
        raise ConfigError("pipeline.yaml root must be a mapping")

    alerting = raw.get("alerting")
    if not isinstance(alerting, Mapping):
        raise ConfigError("Missing required config key 'alerting'")
    webhook = alerting.get("webhook")
    if not isinstance(webhook, Mapping):
        raise ConfigError("Missing required config key 'alerting.webhook'")
    if "enabled" not in webhook:
        raise ConfigError("Missing required config key 'alerting.webhook.enabled'")
    enabled = webhook["enabled"]
    if not isinstance(enabled, bool):
        raise ConfigError("Config key 'alerting.webhook.enabled' must be a boolean")

    if not enabled:
        return False, None

    url = environ.get("ALERT_WEBHOOK_URL")
    if url is None or not url.strip():
        raise ConfigError(
            "ALERT_WEBHOOK_URL is required when alerting.webhook.enabled is true"
        )
    return True, url.strip()


def on_task_failure(context: Mapping[str, Any]) -> None:
    """Emit ``alert.task_failed`` and optionally POST a Slack webhook.

    Wired once through Dag ``default_args``. In Airflow 3.3.0, callback output
    appears in the Dag processor logs, not the task log.
    """
    dag = context.get("dag")
    task = context.get("task")
    run_id = context.get("run_id")
    exception = context.get("exception")
    dag_id = getattr(dag, "dag_id", None)
    task_id = getattr(task, "task_id", None)
    pipeline = dag_id if isinstance(dag_id, str) else "unknown"

    logger.error(
        "Task failed dag_id=%s task_id=%s run_id=%s exception=%s",
        dag_id,
        task_id,
        run_id,
        exception,
        extra={
            "event": "alert.task_failed",
            "job_id": run_id,
            "pipeline": pipeline,
            "dag_id": dag_id,
            "task_id": task_id,
        },
    )

    enabled, url = _webhook_settings(os.environ)
    if not enabled or url is None:
        return

    text = (
        f"[{pipeline}] task failed\n"
        f"dag={dag_id} task={task_id} run_id={run_id}\n"
        f"exception={exception}"
    )
    send_slack_webhook(url, {"text": text})
