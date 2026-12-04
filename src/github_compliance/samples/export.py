"""Export bronze JSON and silver Parquet samples into ``samples/``.

Mitigates the brief's local JSON/Parquet expectation while production storage
uses MinIO NDJSON (bronze) and Delta (silver).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
from typing import Any

from github_compliance.config import PipelineConfig, load_pipeline_config
from shared.storage import read_delta_table
from shared.storage.bronze_reader import BronzeReader
from shared.storage.minio_client import build_minio_client

logger = logging.getLogger(__name__)

BRONZE_DATASETS = (
    "repositories",
    "pull_requests",
    "reviews",
    "pull_request_commits",
    "commit_statuses",
    "check_runs",
    "branch_required_checks",
    "extraction_errors",
)

SILVER_DATASETS = (
    "pull_requests",
    "reviews",
    "pull_request_commits",
    "commit_statuses",
    "check_runs",
    "branch_required_checks",
    "pr_compliance",
)

DEFAULT_BRONZE_LIMIT = 25


def _prefer_partition_key(object_name: str) -> tuple[int, str]:
    """Sort key: prefer the Phase 3/4 backfill day, then newest keys."""
    preferred = "year=2026/month=11/day=30/" in object_name
    return (0 if preferred else 1, object_name)


def _latest_bronze_object(client: Any, bucket: str, dataset: str) -> str | None:
    prefix = f"dataset={dataset}/"
    keys: list[str] = []
    for obj in client.list_objects(bucket, prefix=prefix, recursive=True):
        name = str(obj.object_name)
        if name.endswith(".ndjson") and (obj.size or 0) > 0:
            keys.append(name)
    if not keys:
        return None
    keys.sort(key=_prefer_partition_key)
    return keys[0]


def export_bronze_json(
    config: PipelineConfig,
    output_dir: Path,
    *,
    limit: int,
) -> list[Path]:
    """Write capped JSON arrays from bronze NDJSON into ``output_dir/bronze``."""
    if limit < 1:
        raise ValueError("bronze sample limit must be >= 1")
    bronze_dir = output_dir / "bronze"
    bronze_dir.mkdir(parents=True, exist_ok=True)
    client = build_minio_client(config.storage)
    reader = BronzeReader(client, bucket=config.storage.bronze_bucket)
    written: list[Path] = []

    for dataset in BRONZE_DATASETS:
        key = _latest_bronze_object(client, config.storage.bronze_bucket, dataset)
        if key is None:
            logger.warning(
                "no non-empty bronze object for dataset=%s; skipping",
                dataset,
                extra={"event": "samples.bronze.skip", "pipeline": "github_compliance"},
            )
            continue
        records = reader.read_object_key(key)[:limit]
        # Drop reader-only audit field so samples look like bronze envelopes.
        payloads = [{k: v for k, v in row.items() if k != "file_location"} for row in records]
        path = bronze_dir / f"{dataset}.json"
        path.write_text(json.dumps(payloads, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
        logger.info(
            "exported bronze sample dataset=%s rows=%s source=%s",
            dataset,
            len(payloads),
            key,
            extra={"event": "samples.bronze.written", "pipeline": "github_compliance"},
        )
    return written


def export_silver_parquet(config: PipelineConfig, output_dir: Path) -> list[Path]:
    """Write silver Delta tables as Parquet under ``output_dir/silver``."""
    silver_dir = output_dir / "silver"
    silver_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for dataset in SILVER_DATASETS:
        frame = read_delta_table(config.storage, dataset)
        path = silver_dir / f"{dataset}.parquet"
        frame.to_parquet(path, index=False)
        written.append(path)
        logger.info(
            "exported silver sample dataset=%s rows=%s",
            dataset,
            len(frame),
            extra={"event": "samples.silver.written", "pipeline": "github_compliance"},
        )
    return written


def export_samples(
    config: PipelineConfig,
    output_dir: Path,
    *,
    bronze_limit: int = DEFAULT_BRONZE_LIMIT,
) -> dict[str, Any]:
    """Export bronze JSON and silver Parquet samples; return a summary dict."""
    output_dir.mkdir(parents=True, exist_ok=True)
    bronze_paths = export_bronze_json(config, output_dir, limit=bronze_limit)
    silver_paths = export_silver_parquet(config, output_dir)
    if not bronze_paths:
        raise RuntimeError("No bronze samples exported; bronze bucket appears empty")
    if not silver_paths:
        raise RuntimeError("No silver samples exported; silver tables appear empty")
    manifest = {
        "bronze": [str(path.relative_to(output_dir)) for path in bronze_paths],
        "silver": [str(path.relative_to(output_dir)) for path in silver_paths],
        "bronze_limit": bronze_limit,
    }
    (output_dir / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for ``python -m github_compliance.samples.export``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("/opt/airflow/samples"),
        help="Destination directory for sample files",
    )
    parser.add_argument(
        "--bronze-limit",
        type=int,
        default=DEFAULT_BRONZE_LIMIT,
        help="Max bronze envelope rows per dataset JSON file",
    )
    args = parser.parse_args(argv)

    config_path = os.environ.get("PIPELINE_CONFIG_PATH")
    if config_path is None or not config_path.strip():
        raise RuntimeError("PIPELINE_CONFIG_PATH is required")
    config = load_pipeline_config(Path(config_path))
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    manifest = export_samples(config, args.output, bronze_limit=args.bronze_limit)
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
