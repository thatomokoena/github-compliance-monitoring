"""Shared Airflow alerting helpers."""

from shared.alerting.callbacks import on_task_failure
from shared.alerting.webhook import send_slack_webhook

__all__ = ["on_task_failure", "send_slack_webhook"]
