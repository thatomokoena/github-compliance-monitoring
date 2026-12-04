"""Delta Lake helpers for idempotent silver writes to MinIO."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pandas as pd
from deltalake import DeltaTable, write_deltalake

from shared.config import StorageConfig


def storage_options(config: StorageConfig) -> dict[str, str]:
    """Build ``deltalake`` / object-store options for MinIO."""
    return {
        "AWS_ACCESS_KEY_ID": config.access_key,
        "AWS_SECRET_ACCESS_KEY": config.secret_key,
        "AWS_ENDPOINT_URL": config.endpoint_url,
        "AWS_REGION": config.region,
        "AWS_S3_ALLOW_UNSAFE_RENAME": "true",
        "AWS_ALLOW_HTTP": "true",
    }


def silver_table_uri(config: StorageConfig, dataset: str) -> str:
    """Return ``s3://<silver_bucket>/dataset=<name>`` table root."""
    return f"s3://{config.silver_bucket}/dataset={dataset}"


def read_delta_table(config: StorageConfig, dataset: str) -> pd.DataFrame:
    """Read a silver Delta table into a Pandas DataFrame.

    Raises:
        FileNotFoundError: When the Delta table does not exist yet.
    """
    uri = silver_table_uri(config, dataset)
    options = storage_options(config)
    if not _table_exists(uri, options):
        raise FileNotFoundError(f"Silver Delta table not found: {uri}")
    table = DeltaTable(uri, storage_options=options)
    return table.to_pandas()


def merge_dataframe(
    config: StorageConfig,
    *,
    dataset: str,
    frame: pd.DataFrame,
    merge_keys: list[str],
) -> dict[str, Any]:
    """MERGE ``frame`` into the silver Delta table on ``merge_keys``.

    Creates the table on first write. Returns a small stats dict.
    """
    if frame.empty:
        return {"dataset": dataset, "rows": 0, "created": False}

    missing = [key for key in merge_keys if key not in frame.columns]
    if missing:
        raise ValueError(f"MERGE keys missing from '{dataset}' frame: {missing}")

    uri = silver_table_uri(config, dataset)
    options = storage_options(config)
    predicate = " AND ".join(f"target.`{key}` = source.`{key}`" for key in merge_keys)

    if _table_exists(uri, options):
        table = DeltaTable(uri, storage_options=options)
        (
            table.merge(
                source=frame,
                predicate=predicate,
                source_alias="source",
                target_alias="target",
                merge_schema=True,
            )
            .when_matched_update_all()
            .when_not_matched_insert_all()
            .execute()
        )
        return {"dataset": dataset, "rows": int(len(frame)), "created": False}

    write_deltalake(
        uri,
        frame,
        mode="overwrite",
        storage_options=options,
    )
    return {"dataset": dataset, "rows": int(len(frame)), "created": True}


def _table_exists(uri: str, options: dict[str, str]) -> bool:
    try:
        DeltaTable(uri, storage_options=options)
    except Exception:
        # Local path fallback for unit tests writing to tmp directories.
        parsed = urlparse(uri)
        if parsed.scheme in {"", "file"}:
            path = Path(parsed.path if parsed.scheme == "file" else uri)
            return (path / "_delta_log").exists()
        return False
    else:
        return True
