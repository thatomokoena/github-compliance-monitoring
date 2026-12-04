"""Gold load: upsert silver ``pr_compliance`` into Postgres."""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import psycopg2
import psycopg2.extras
from psycopg2.extensions import connection as PgConnection

from github_compliance.config import GoldConfig, PipelineConfig, load_pipeline_config
from shared.audit import add_audit_columns
from shared.storage import read_delta_table

logger = logging.getLogger(__name__)

GOLD_COLUMNS = (
    "organization",
    "repository",
    "pr_number",
    "pr_title",
    "author",
    "merged_at",
    "code_review_passed",
    "status_checks_passed",
    "is_compliant",
    "is_bot_author",
    "approved_review_count",
    "commit_count",
    "required_checks",
    "required_checks_source",
    "run_id",
    "extracted_at",
    "file_location",
    "processed_at",
    "loaded_at",
)

_UPSERT_SQL = """
INSERT INTO gold.pr_compliance (
    organization,
    repository,
    pr_number,
    pr_title,
    author,
    merged_at,
    code_review_passed,
    status_checks_passed,
    is_compliant,
    is_bot_author,
    approved_review_count,
    commit_count,
    required_checks,
    required_checks_source,
    run_id,
    extracted_at,
    file_location,
    processed_at,
    loaded_at
) VALUES (
    %(organization)s,
    %(repository)s,
    %(pr_number)s,
    %(pr_title)s,
    %(author)s,
    %(merged_at)s,
    %(code_review_passed)s,
    %(status_checks_passed)s,
    %(is_compliant)s,
    %(is_bot_author)s,
    %(approved_review_count)s,
    %(commit_count)s,
    %(required_checks)s,
    %(required_checks_source)s,
    %(run_id)s,
    %(extracted_at)s,
    %(file_location)s,
    %(processed_at)s,
    %(loaded_at)s
)
ON CONFLICT (organization, repository, pr_number) DO UPDATE SET
    pr_title = EXCLUDED.pr_title,
    author = EXCLUDED.author,
    merged_at = EXCLUDED.merged_at,
    code_review_passed = EXCLUDED.code_review_passed,
    status_checks_passed = EXCLUDED.status_checks_passed,
    is_compliant = EXCLUDED.is_compliant,
    is_bot_author = EXCLUDED.is_bot_author,
    approved_review_count = EXCLUDED.approved_review_count,
    commit_count = EXCLUDED.commit_count,
    required_checks = EXCLUDED.required_checks,
    required_checks_source = EXCLUDED.required_checks_source,
    run_id = EXCLUDED.run_id,
    extracted_at = EXCLUDED.extracted_at,
    file_location = EXCLUDED.file_location,
    processed_at = EXCLUDED.processed_at,
    loaded_at = EXCLUDED.loaded_at
"""


def connect_gold(config: GoldConfig) -> PgConnection:
    """Open a psycopg2 connection to gold Postgres."""
    return psycopg2.connect(
        host=config.host,
        port=config.port,
        dbname=config.database,
        user=config.user,
        password=config.password,
    )


def prepare_gold_frame(frame: pd.DataFrame, *, loaded_at: datetime) -> pd.DataFrame:
    """Select gold columns and set ``loaded_at`` via audit helper."""
    required = [name for name in GOLD_COLUMNS if name != "loaded_at"]
    absent = [name for name in required if name not in frame.columns]
    if absent:
        raise ValueError(f"Silver pr_compliance missing columns for gold: {absent}")
    if frame["processed_at"].isna().any():
        raise ValueError("Silver pr_compliance rows must include non-null processed_at")

    trimmed = frame.loc[:, required].copy()
    trimmed["required_checks"] = trimmed["required_checks"].map(_as_str_list)
    audited = add_audit_columns(trimmed, loaded_at=loaded_at)
    return audited.loc[:, list(GOLD_COLUMNS)]


def _as_str_list(value: object) -> list[str]:
    """Coerce Delta/Pandas array values to a plain ``list[str]`` for Postgres."""
    if value is None:
        raise ValueError("required_checks must not be null")
    if isinstance(value, str):
        raise ValueError("required_checks must be a list of strings, not a string")
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, tuple):
        return [str(item) for item in value]
    # Delta/Pandas may yield numpy.ndarray (Sized + iterable via tolist).
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        converted = tolist()
        if isinstance(converted, list):
            return [str(item) for item in converted]
    raise ValueError(
        f"required_checks must be a list of strings, got {type(value).__name__}"
    )


def upsert_pr_compliance(conn: PgConnection, frame: pd.DataFrame) -> int:
    """Upsert gold rows; return number of rows submitted."""
    if frame.empty:
        return 0
    records = frame.where(pd.notnull(frame), None).to_dict(orient="records")
    with conn.cursor() as cursor:
        psycopg2.extras.execute_batch(cursor, _UPSERT_SQL, records, page_size=500)
    conn.commit()
    return len(records)


def count_gold_rows(conn: PgConnection) -> int:
    """Return ``SELECT COUNT(*) FROM gold.pr_compliance``."""
    with conn.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM gold.pr_compliance")
        row = cursor.fetchone()
    if row is None:
        raise RuntimeError("COUNT(*) returned no row")
    return int(row[0])


class GoldLoad:
    """Load silver ``pr_compliance`` into gold Postgres."""

    def __init__(self, config: PipelineConfig) -> None:
        self._config = config

    def run(self, transform_meta: dict[str, Any] | None = None) -> dict[str, Any]:
        """Read silver, upsert into gold, return counts for verification."""
        del transform_meta  # full-table upsert; meta retained for Dag XCom chaining
        loaded_at = datetime.now(tz=UTC)
        silver = read_delta_table(self._config.storage, "pr_compliance")
        gold_frame = prepare_gold_frame(silver, loaded_at=loaded_at)

        conn = connect_gold(self._config.gold)
        try:
            upserted = upsert_pr_compliance(conn, gold_frame)
            gold_count = count_gold_rows(conn)
            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT total_prs, compliant_prs, compliance_rate FROM gold.compliance_summary"
                )
                summary_row = cursor.fetchone()
                cursor.execute("SELECT COUNT(*) FROM gold.violations_by_repository")
                violations_repos = cursor.fetchone()
        finally:
            conn.close()

        summary = {
            "total_prs": int(summary_row[0]) if summary_row else 0,
            "compliant_prs": int(summary_row[1]) if summary_row else 0,
            "compliance_rate": (
                float(summary_row[2]) if summary_row and summary_row[2] is not None else None
            ),
            "violation_repository_rows": int(violations_repos[0]) if violations_repos else 0,
        }
        result = {
            "silver_rows": int(len(silver)),
            "upserted_rows": upserted,
            "gold_rows": gold_count,
            "summary": summary,
            "loaded_at": loaded_at.isoformat(),
        }
        if gold_count != len(silver):
            raise RuntimeError(
                f"Gold row count {gold_count} does not match silver pr_compliance {len(silver)}"
            )
        logger.info(
            "load complete silver=%s gold=%s compliant=%s",
            result["silver_rows"],
            result["gold_rows"],
            summary["compliant_prs"],
            extra={
                "event": "load.complete",
                "pipeline": "github_compliance",
                **result,
            },
        )
        return result


def run_load_from_transform_meta(transform_meta: dict[str, Any]) -> dict[str, Any]:
    """Airflow task entrypoint for load."""
    config_path = os.environ.get("PIPELINE_CONFIG_PATH")
    if config_path is None or not config_path.strip():
        raise RuntimeError("PIPELINE_CONFIG_PATH is required")
    config = load_pipeline_config(Path(config_path))
    return GoldLoad(config).run(transform_meta)
