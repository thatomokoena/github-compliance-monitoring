"""Unit tests for sample export helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest

from github_compliance.samples import export as export_mod
from github_compliance.samples.export import export_bronze_json, export_silver_parquet


def test_export_bronze_json_writes_capped_arrays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = MagicMock()
    config.storage.bronze_bucket = "bronze"
    client = MagicMock()
    obj = MagicMock()
    obj.object_name = (
        "dataset=pull_requests/year=2026/month=11/day=30/backfill__x.ndjson"
    )
    obj.size = 100
    client.list_objects.return_value = [obj]

    reader = MagicMock()
    reader.read_object_key.return_value = [
        {"run_id": "r1", "payload": {"n": i}, "file_location": "s3://bronze/x"}
        for i in range(10)
    ]

    monkeypatch.setattr(export_mod, "build_minio_client", lambda _cfg: client)
    monkeypatch.setattr(
        export_mod,
        "BronzeReader",
        lambda _client, *, bucket: reader,
    )
    monkeypatch.setattr(export_mod, "BRONZE_DATASETS", ("pull_requests",))

    paths = export_bronze_json(config, tmp_path, limit=3)
    assert len(paths) == 1
    data = json.loads(paths[0].read_text(encoding="utf-8"))
    assert len(data) == 3
    assert "file_location" not in data[0]
    assert data[0]["payload"]["n"] == 0


def test_export_silver_parquet_writes_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = MagicMock()
    frame = pd.DataFrame(
        [
            {
                "organization": "home-assistant",
                "repository": "core",
                "pr_number": 1,
                "is_compliant": True,
            }
        ]
    )

    def _read(_cfg: Any, dataset: str) -> pd.DataFrame:
        assert dataset == "pr_compliance"
        return frame

    monkeypatch.setattr(export_mod, "read_delta_table", _read)
    monkeypatch.setattr(export_mod, "SILVER_DATASETS", ("pr_compliance",))
    paths = export_silver_parquet(config, tmp_path)
    assert len(paths) == 1
    loaded = pd.read_parquet(paths[0])
    assert len(loaded) == 1
    assert int(loaded.loc[0, "pr_number"]) == 1
