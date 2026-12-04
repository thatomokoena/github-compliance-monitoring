"""Typed configuration for the github_compliance pipeline.

Loads this pipeline's ``config/pipeline.yaml`` plus environment variables.
Missing or invalid required values raise immediately.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from shared.config import (
    AlertingConfig,
    ConfigError,
    RateLimitConfig,
    StorageConfig,
    load_alerting,
    load_rate_limit,
    load_storage,
    load_yaml_mapping,
    require_env,
    require_int,
    require_mapping,
    require_str,
)

# Re-export shared types that pipeline callers and tests import together.
__all__ = [
    "AlertingConfig",
    "ConcurrencyConfig",
    "ConfigError",
    "GitHubConfig",
    "GoldConfig",
    "PipelineConfig",
    "PipelineSettings",
    "RateLimitConfig",
    "StorageConfig",
    "default_config_path",
    "load_pipeline_config",
]


@dataclass(frozen=True)
class ConcurrencyConfig:
    """Bounded worker pool for concurrent GitHub child fetches."""

    max_workers: int


@dataclass(frozen=True)
class GitHubConfig:
    """GitHub REST API client settings."""

    base_url: str
    api_version: str
    user_agent: str
    per_page: int
    organization: str
    token: str
    rate_limit: RateLimitConfig
    transient_retry: RateLimitConfig
    concurrency: ConcurrencyConfig


@dataclass(frozen=True)
class PipelineSettings:
    """Top-level pipeline behaviour."""

    default_backfill_days: int


@dataclass(frozen=True)
class GoldConfig:
    """Gold Postgres connection settings (host/port from YAML; secrets from env)."""

    host: str
    port: int
    database: str
    user: str
    password: str


@dataclass(frozen=True)
class PipelineConfig:
    """Root configuration for the compliance pipeline."""

    github: GitHubConfig
    storage: StorageConfig
    alerting: AlertingConfig
    gold: GoldConfig
    pipeline: PipelineSettings


def default_config_path() -> Path:
    """Return the path to this pipeline's packaged ``pipeline.yaml``."""
    return Path(__file__).resolve().parent / "config" / "pipeline.yaml"


def _load_transient_retry(github: Mapping[str, object]) -> RateLimitConfig:
    """Load transient 5xx/connection retry settings (same shape as rate_limit)."""
    transient = require_mapping(github.get("transient_retry"), "github.transient_retry")
    max_retries = require_int(transient, "max_retries", "github.transient_retry")
    min_backoff = require_int(transient, "min_backoff_seconds", "github.transient_retry")
    if max_retries < 0:
        raise ConfigError("Config key 'github.transient_retry.max_retries' must be >= 0")
    if min_backoff < 1:
        raise ConfigError(
            "Config key 'github.transient_retry.min_backoff_seconds' must be >= 1"
        )
    return RateLimitConfig(max_retries=max_retries, min_backoff_seconds=min_backoff)


def _load_concurrency(github: Mapping[str, object]) -> ConcurrencyConfig:
    concurrency = require_mapping(github.get("concurrency"), "github.concurrency")
    max_workers = require_int(concurrency, "max_workers", "github.concurrency")
    if max_workers < 1:
        raise ConfigError("Config key 'github.concurrency.max_workers' must be >= 1")
    if max_workers > 100:
        raise ConfigError(
            "Config key 'github.concurrency.max_workers' must be <= 100 "
            "(GitHub secondary rate-limit guidance)"
        )
    return ConcurrencyConfig(max_workers=max_workers)


def _load_github(data: Mapping[str, object], token: str) -> GitHubConfig:
    github = require_mapping(data.get("github"), "github")
    return GitHubConfig(
        base_url=require_str(github, "base_url", "github").rstrip("/"),
        api_version=require_str(github, "api_version", "github"),
        user_agent=require_str(github, "user_agent", "github"),
        per_page=require_int(github, "per_page", "github"),
        organization=require_str(github, "organization", "github"),
        token=token,
        rate_limit=load_rate_limit(github, "github"),
        transient_retry=_load_transient_retry(github),
        concurrency=_load_concurrency(github),
    )


def _load_pipeline_settings(data: Mapping[str, object]) -> PipelineSettings:
    pipeline = require_mapping(data.get("pipeline"), "pipeline")
    days = require_int(pipeline, "default_backfill_days", "pipeline")
    if days < 1:
        raise ConfigError("Config key 'pipeline.default_backfill_days' must be >= 1")
    return PipelineSettings(default_backfill_days=days)


def _load_gold(data: Mapping[str, object], environ: Mapping[str, str]) -> GoldConfig:
    gold = require_mapping(data.get("gold"), "gold")
    port = require_int(gold, "port", "gold")
    if port < 1 or port > 65535:
        raise ConfigError("Config key 'gold.port' must be between 1 and 65535")
    return GoldConfig(
        host=require_str(gold, "host", "gold"),
        port=port,
        database=require_env(environ, "GOLD_POSTGRES_DB"),
        user=require_env(environ, "GOLD_POSTGRES_USER"),
        password=require_env(environ, "GOLD_POSTGRES_PASSWORD"),
    )


def load_pipeline_config(
    config_path: Path | str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> PipelineConfig:
    """Load and validate this pipeline's configuration.

    Args:
        config_path: Path to ``pipeline.yaml``. Defaults to the packaged file under
            ``github_compliance/config/``.
        environ: Environment mapping; defaults to ``os.environ``.

    Returns:
        A validated :class:`PipelineConfig`.

    Raises:
        ConfigError: If the file, keys or required env vars are missing or invalid.
    """
    env = environ if environ is not None else os.environ
    path = Path(config_path) if config_path is not None else default_config_path()
    token = require_env(env, "GITHUB_TOKEN")
    root = load_yaml_mapping(path)
    return PipelineConfig(
        github=_load_github(root, token),
        storage=load_storage(root, env),
        alerting=load_alerting(root, env),
        gold=_load_gold(root, env),
        pipeline=_load_pipeline_settings(root),
    )
