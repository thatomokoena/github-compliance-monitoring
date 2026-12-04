"""Shared infrastructure configuration (storage, alerting) and load helpers.

Missing or invalid required values raise immediately. There are no fallback defaults
for values we expect to exist.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import yaml


class ConfigError(ValueError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class RateLimitConfig:
    """Rate-limit wait behaviour for HTTP API clients."""

    max_retries: int
    min_backoff_seconds: int


@dataclass(frozen=True)
class StorageConfig:
    """Object-store settings for bronze and silver."""

    bronze_bucket: str
    silver_bucket: str
    endpoint_url: str
    region: str
    access_key: str
    secret_key: str


@dataclass(frozen=True)
class WebhookAlertConfig:
    """Optional Slack-compatible webhook alerting."""

    enabled: bool
    url: str | None


@dataclass(frozen=True)
class AlertingConfig:
    """Alerting settings."""

    webhook: WebhookAlertConfig


def require_mapping(value: Any, path: str) -> Mapping[str, Any]:
    """Require ``value`` to be a mapping."""
    if not isinstance(value, Mapping):
        raise ConfigError(f"Expected a mapping at '{path}', got {type(value).__name__}")
    return value


def require_str(data: Mapping[str, Any], key: str, path: str) -> str:
    """Require a non-empty string at ``data[key]``."""
    if key not in data:
        raise ConfigError(f"Missing required config key '{path}.{key}'")
    value = data[key]
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"Config key '{path}.{key}' must be a non-empty string")
    return value


def require_int(data: Mapping[str, Any], key: str, path: str) -> int:
    """Require an integer at ``data[key]``."""
    if key not in data:
        raise ConfigError(f"Missing required config key '{path}.{key}'")
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"Config key '{path}.{key}' must be an integer")
    return value


def require_bool(data: Mapping[str, Any], key: str, path: str) -> bool:
    """Require a boolean at ``data[key]``."""
    if key not in data:
        raise ConfigError(f"Missing required config key '{path}.{key}'")
    value = data[key]
    if not isinstance(value, bool):
        raise ConfigError(f"Config key '{path}.{key}' must be a boolean")
    return value


def require_env(environ: Mapping[str, str], key: str) -> str:
    """Require a non-empty environment variable."""
    value = environ.get(key)
    if value is None or not value.strip():
        raise ConfigError(f"{key} is required and must be a non-empty string")
    return value.strip()


def load_rate_limit(data: Mapping[str, Any], path: str) -> RateLimitConfig:
    """Load rate-limit settings from a nested mapping."""
    rate_limit = require_mapping(data.get("rate_limit"), f"{path}.rate_limit")
    max_retries = require_int(rate_limit, "max_retries", f"{path}.rate_limit")
    min_backoff = require_int(rate_limit, "min_backoff_seconds", f"{path}.rate_limit")
    if max_retries < 0:
        raise ConfigError(f"Config key '{path}.rate_limit.max_retries' must be >= 0")
    if min_backoff < 1:
        raise ConfigError(
            f"Config key '{path}.rate_limit.min_backoff_seconds' must be >= 1"
        )
    return RateLimitConfig(max_retries=max_retries, min_backoff_seconds=min_backoff)


def load_storage(data: Mapping[str, Any], environ: Mapping[str, str]) -> StorageConfig:
    """Load object-store settings from YAML + env credentials."""
    storage = require_mapping(data.get("storage"), "storage")
    return StorageConfig(
        bronze_bucket=require_str(storage, "bronze_bucket", "storage"),
        silver_bucket=require_str(storage, "silver_bucket", "storage"),
        endpoint_url=require_str(storage, "endpoint_url", "storage").rstrip("/"),
        region=require_str(storage, "region", "storage"),
        access_key=require_env(environ, "MINIO_ROOT_USER"),
        secret_key=require_env(environ, "MINIO_ROOT_PASSWORD"),
    )


def load_alerting(data: Mapping[str, Any], environ: Mapping[str, str]) -> AlertingConfig:
    """Load alerting settings; require webhook URL when enabled."""
    alerting = require_mapping(data.get("alerting"), "alerting")
    webhook = require_mapping(alerting.get("webhook"), "alerting.webhook")
    enabled = require_bool(webhook, "enabled", "alerting.webhook")
    url: str | None = None
    if enabled:
        url = require_env(environ, "ALERT_WEBHOOK_URL")
    return AlertingConfig(webhook=WebhookAlertConfig(enabled=enabled, url=url))


def load_yaml_mapping(path: Any) -> Mapping[str, Any]:
    """Load a YAML file and require the root to be a mapping."""
    from pathlib import Path

    file_path = Path(path)
    if not file_path.is_file():
        raise ConfigError(f"Config file not found: {file_path}")
    with file_path.open(encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    return require_mapping(raw, "<root>")
