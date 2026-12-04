"""Unit tests for typed config loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from github_compliance.config import ConfigError, load_pipeline_config
from shared.config import ConfigError as SharedConfigError

VALID_YAML = """
github:
  base_url: "https://api.github.com"
  api_version: "2026-03-10"
  user_agent: "test/0.1"
  per_page: 100
  organization: "home-assistant"
  rate_limit:
    max_retries: 5
    min_backoff_seconds: 60
  transient_retry:
    max_retries: 5
    min_backoff_seconds: 1
  concurrency:
    max_workers: 8
storage:
  bronze_bucket: "bronze"
  silver_bucket: "silver"
  endpoint_url: "http://minio:9000"
  region: "us-east-1"
alerting:
  webhook:
    enabled: false
gold:
  host: "gold-postgres"
  port: 5432
pipeline:
  default_backfill_days: 7
"""

ENV = {
    "GITHUB_TOKEN": "secret",
    "MINIO_ROOT_USER": "minio",
    "MINIO_ROOT_PASSWORD": "minio123456",
    "GOLD_POSTGRES_USER": "gold",
    "GOLD_POSTGRES_PASSWORD": "gold",
    "GOLD_POSTGRES_DB": "gold",
}


def test_config_error_is_shared() -> None:
    assert ConfigError is SharedConfigError


def test_load_pipeline_config(tmp_path: Path) -> None:
    config_file = tmp_path / "pipeline.yaml"
    config_file.write_text(VALID_YAML, encoding="utf-8")
    config = load_pipeline_config(config_file, environ=ENV)
    assert config.github.api_version == "2026-03-10"
    assert config.github.organization == "home-assistant"
    assert config.storage.bronze_bucket == "bronze"
    assert config.alerting.webhook.enabled is False
    assert config.gold.host == "gold-postgres"
    assert config.gold.port == 5432
    assert config.gold.user == "gold"
    assert config.github.transient_retry.max_retries == 5
    assert config.github.concurrency.max_workers == 8
    assert config.pipeline.default_backfill_days == 7


def test_missing_gold_password_fails_fast(tmp_path: Path) -> None:
    config_file = tmp_path / "pipeline.yaml"
    config_file.write_text(VALID_YAML, encoding="utf-8")
    env = {key: value for key, value in ENV.items() if key != "GOLD_POSTGRES_PASSWORD"}
    with pytest.raises(ConfigError, match="GOLD_POSTGRES_PASSWORD"):
        load_pipeline_config(config_file, environ=env)


def test_missing_token_fails_fast(tmp_path: Path) -> None:
    config_file = tmp_path / "pipeline.yaml"
    config_file.write_text(VALID_YAML, encoding="utf-8")
    with pytest.raises(ConfigError, match="GITHUB_TOKEN"):
        load_pipeline_config(
            config_file,
            environ={
                "MINIO_ROOT_USER": "minio",
                "MINIO_ROOT_PASSWORD": "minio123456",
            },
        )


def test_webhook_enabled_requires_url(tmp_path: Path) -> None:
    config_file = tmp_path / "pipeline.yaml"
    config_file.write_text(
        VALID_YAML.replace("enabled: false", "enabled: true"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="ALERT_WEBHOOK_URL"):
        load_pipeline_config(config_file, environ=ENV)


def test_missing_key_fails_fast(tmp_path: Path) -> None:
    config_file = tmp_path / "pipeline.yaml"
    config_file.write_text(
        VALID_YAML.replace("  per_page: 100\n", ""),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="per_page"):
        load_pipeline_config(config_file, environ=ENV)
