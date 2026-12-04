"""Unit tests for bronze branch_required_checks extraction."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

from github_compliance.api import GitHubClient, NotFoundError
from github_compliance.bronze import extract as extract_mod
from github_compliance.bronze.extract import BronzeExtract
from github_compliance.config import (
    AlertingConfig,
    ConcurrencyConfig,
    GitHubConfig,
    GoldConfig,
    PipelineConfig,
    PipelineSettings,
    RateLimitConfig,
    StorageConfig,
)
from shared.config import WebhookAlertConfig


def _pipeline_config() -> PipelineConfig:
    rate = RateLimitConfig(max_retries=1, min_backoff_seconds=1)
    return PipelineConfig(
        github=GitHubConfig(
            base_url="https://api.github.com",
            api_version="2026-03-10",
            user_agent="test",
            per_page=100,
            organization="home-assistant",
            token="t",
            rate_limit=rate,
            transient_retry=RateLimitConfig(max_retries=1, min_backoff_seconds=1),
            concurrency=ConcurrencyConfig(max_workers=2),
        ),
        storage=StorageConfig(
            bronze_bucket="bronze",
            silver_bucket="silver",
            endpoint_url="http://localhost:9000",
            region="us-east-1",
            access_key="x",
            secret_key="y",
        ),
        gold=GoldConfig(
            host="localhost",
            port=5433,
            database="gold",
            user="gold",
            password="gold",
        ),
        alerting=AlertingConfig(webhook=WebhookAlertConfig(enabled=False, url=None)),
        pipeline=PipelineSettings(default_backfill_days=7),
    )


def _client(handler: Any) -> GitHubClient:
    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(
        transport=transport,
        base_url="https://api.github.com",
        follow_redirects=True,
    )
    return GitHubClient(
        _pipeline_config().github,
        client=http_client,
        sleep=lambda _s: None,
        clock=lambda: 1_700_000_000.0,
    )


def _extract(client: GitHubClient, monkeypatch: pytest.MonkeyPatch) -> BronzeExtract:
    monkeypatch.setattr(extract_mod, "build_minio_client", lambda _cfg: MagicMock())
    return BronzeExtract(_pipeline_config(), client=client)


def test_extract_branch_required_checks_writes_union_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/rules/branches/dev"):
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "required_status_checks",
                        "parameters": {
                            "required_status_checks": [
                                {"context": "ha-bot", "integration_id": 1}
                            ]
                        },
                    }
                ],
            )
        if path.endswith("/branches/dev"):
            return httpx.Response(
                200,
                json={
                    "name": "dev",
                    "protection": {
                        "required_status_checks": {
                            "contexts": ["ci"],
                            "checks": [{"context": "ci", "app_id": 1}],
                        }
                    },
                },
            )
        return httpx.Response(404, json={"message": "not found"})

    extract = _extract(_client(handler), monkeypatch)
    writer = MagicMock()
    extract._writers["branch_required_checks"] = writer
    extract._writers["extraction_errors"] = MagicMock()
    extract._prs_by_base = {("home-assistant", "core", "dev"): [1, 2]}

    extract._extract_branch_required_checks(run_id="run-1")

    writer.write_envelope.assert_called_once()
    envelope = writer.write_envelope.call_args.args[0]
    assert envelope["owner"] == "home-assistant"
    assert envelope["repo"] == "core"
    assert envelope["base_ref"] == "dev"
    assert envelope["payload"]["rules"][0]["type"] == "required_status_checks"
    assert envelope["payload"]["protection"]["required_status_checks"]["contexts"] == ["ci"]
    extract._writers["extraction_errors"].write_envelope.assert_not_called()


def test_extract_branch_required_checks_quarantines_prs_on_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not Found"})

    extract = _extract(_client(handler), monkeypatch)
    extract._writers["branch_required_checks"] = MagicMock()
    errors = MagicMock()
    extract._writers["extraction_errors"] = errors
    extract._prs_by_base = {("home-assistant", "core", "gone"): [10, 11]}

    extract._extract_branch_required_checks(run_id="run-1")

    extract._writers["branch_required_checks"].write_envelope.assert_not_called()
    assert errors.write_envelope.call_count == 2
    pr_numbers = {
        call.args[0]["pr_number"] for call in errors.write_envelope.call_args_list
    }
    assert pr_numbers == {10, 11}
    assert extract._rejected == 2


def test_not_found_raises_from_client() -> None:
    client = _client(lambda request: httpx.Response(404, json={"message": "Not Found"}))
    with pytest.raises(NotFoundError):
        client.get("/repos/home-assistant/core/branches/missing")
