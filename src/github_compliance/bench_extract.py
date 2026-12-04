"""Timed extract harness for Phase 6 bonus baseline vs treatment.

Writes append-only JSON under ``docs/evidence/phase6_bench/`` (never overwrites).
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from github_compliance.bronze.extract import BronzeExtract
from github_compliance.config import load_pipeline_config


def _parse_iso(value: str) -> datetime:
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"Interval bound must be timezone-aware: {value}")
    return parsed.astimezone(UTC)


def _max_workers(config: Any) -> int:
    concurrency = getattr(config.github, "concurrency", None)
    if concurrency is None:
        return 1
    return int(concurrency.max_workers)


def run_bench(
    *,
    condition: str,
    data_interval_start: datetime,
    data_interval_end: datetime,
    output_dir: Path,
    config_path: Path,
) -> dict[str, Any]:
    """Run one timed extract and append a JSON result file."""
    if condition not in {"serial", "concurrent", "control"}:
        raise ValueError(f"Unknown condition: {condition}")
    output_dir.mkdir(parents=True, exist_ok=True)
    config = load_pipeline_config(config_path)
    max_workers = _max_workers(config)
    stamp = datetime.now(tz=UTC).strftime("%Y-%m-%dT%H-%M-%SZ")
    run_id = f"bench_{condition}__{stamp}"

    extract = BronzeExtract(config)
    try:
        # Probe remaining before work via a cheap authenticated request if possible.
        remaining_start: int | None = None
        try:
            probe = extract._client.get("/rate_limit")  # noqa: SLF001
            body = probe.body if isinstance(probe.body, dict) else {}
            core = body.get("resources", {}).get("core", {}) if isinstance(body, dict) else {}
            if isinstance(core, dict) and isinstance(core.get("remaining"), int):
                remaining_start = core["remaining"]
            elif probe.rate_limit.remaining is not None:
                remaining_start = probe.rate_limit.remaining
        except Exception:
            remaining_start = None

        result = extract.run(
            run_id=run_id,
            data_interval_start=data_interval_start,
            data_interval_end=data_interval_end,
        )
    finally:
        extract.close()

    contaminated = False
    contaminated_reason: str | None = None
    # Primary contamination flag: remaining_end == 0 after a large call volume.
    if (
        remaining_start is not None
        and result.api_calls > 0
        and result.rate_limit_remaining == 0
    ):
        contaminated = True
        contaminated_reason = "rate_limit_remaining_end_is_zero"

    record: dict[str, Any] = {
        "condition": condition,
        "max_workers": max_workers,
        "timestamp": datetime.now(tz=UTC).isoformat(),
        "run_id": run_id,
        "data_interval_start": data_interval_start.isoformat(),
        "data_interval_end": data_interval_end.isoformat(),
        "wall_seconds": result.duration_seconds,
        "api_calls": result.api_calls,
        "repos": result.repos,
        "prs": result.prs,
        "rejected": result.rejected,
        "rate_limit_remaining_start": remaining_start,
        "rate_limit_remaining_end": result.rate_limit_remaining,
        "contaminated": contaminated,
        "contaminated_reason": contaminated_reason,
        "line_counts": result.line_counts,
    }
    out_path = output_dir / f"{condition}_{stamp}.json"
    out_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    record["evidence_path"] = str(out_path)
    return record


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--condition",
        required=True,
        choices=("serial", "concurrent", "control"),
        help="Label for this run (serial baseline, concurrent treatment, or max_workers=1 control)",
    )
    parser.add_argument(
        "--start",
        default="2026-11-30T00:00:00+00:00",
        help="Inclusive data_interval_start (ISO-8601)",
    )
    parser.add_argument(
        "--end",
        default="2026-12-01T00:00:00+00:00",
        help="Exclusive data_interval_end (ISO-8601)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/opt/airflow/docs/evidence/phase6_bench"),
        help="Directory for append-only JSON results",
    )
    args = parser.parse_args(argv)

    config_path = os.environ.get("PIPELINE_CONFIG_PATH")
    if config_path is None or not config_path.strip():
        raise RuntimeError("PIPELINE_CONFIG_PATH is required")

    record = run_bench(
        condition=args.condition,
        data_interval_start=_parse_iso(args.start),
        data_interval_end=_parse_iso(args.end),
        output_dir=args.output_dir,
        config_path=Path(config_path),
    )
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
