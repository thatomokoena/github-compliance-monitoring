"""Unit tests for failure alerting helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from shared.alerting.callbacks import _webhook_settings, on_task_failure
from shared.config import ConfigError


def _write_config(path: Path, *, enabled: bool) -> None:
    path.write_text(
        f"""
alerting:
  webhook:
    enabled: {"true" if enabled else "false"}
""",
        encoding="utf-8",
    )


def test_webhook_disabled(tmp_path: Path) -> None:
    config = tmp_path / "pipeline.yaml"
    _write_config(config, enabled=False)
    enabled, url = _webhook_settings({"PIPELINE_CONFIG_PATH": str(config)})
    assert enabled is False
    assert url is None


def test_webhook_enabled_missing_url_fails(tmp_path: Path) -> None:
    config = tmp_path / "pipeline.yaml"
    _write_config(config, enabled=True)
    with pytest.raises(ConfigError, match="ALERT_WEBHOOK_URL"):
        _webhook_settings({"PIPELINE_CONFIG_PATH": str(config)})


def test_on_task_failure_logs_without_webhook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = tmp_path / "pipeline.yaml"
    _write_config(config, enabled=False)
    monkeypatch.setenv("PIPELINE_CONFIG_PATH", str(config))

    class _Dag:
        dag_id = "github_compliance"

    class _Task:
        task_id = "extract"

    context: dict[str, Any] = {
        "dag": _Dag(),
        "task": _Task(),
        "run_id": "manual__test",
        "exception": RuntimeError("boom"),
    }
    with caplog.at_level("ERROR"):
        on_task_failure(context)
    assert any("Task failed" in record.message for record in caplog.records)
