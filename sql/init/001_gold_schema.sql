-- Gold schema for PR compliance (Phase 1 creates structure; Phase 4 loads data).

CREATE SCHEMA IF NOT EXISTS gold;

CREATE TABLE IF NOT EXISTS gold.pr_compliance (
    organization            TEXT        NOT NULL,
    repository              TEXT        NOT NULL,
    pr_number               INTEGER     NOT NULL,
    pr_title                TEXT        NOT NULL,
    author                  TEXT        NOT NULL,
    merged_at               TIMESTAMPTZ NOT NULL,
    code_review_passed      BOOLEAN     NOT NULL,
    status_checks_passed    BOOLEAN     NOT NULL,
    is_compliant            BOOLEAN     NOT NULL,
    is_bot_author           BOOLEAN     NOT NULL,
    approved_review_count   INTEGER     NOT NULL,
    commit_count            INTEGER     NOT NULL,
    required_checks         TEXT[]      NOT NULL,
    required_checks_source  TEXT        NOT NULL,
    run_id                  TEXT        NOT NULL,
    extracted_at            TIMESTAMPTZ NOT NULL,
    file_location           TEXT        NOT NULL,
    processed_at            TIMESTAMPTZ NOT NULL,
    loaded_at               TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (organization, repository, pr_number)
);

CREATE OR REPLACE VIEW gold.compliance_summary AS
SELECT
    COUNT(*)::BIGINT AS total_prs,
    COUNT(*) FILTER (WHERE is_compliant)::BIGINT AS compliant_prs,
    CASE
        WHEN COUNT(*) = 0 THEN NULL
        ELSE ROUND(
            (COUNT(*) FILTER (WHERE is_compliant))::NUMERIC / COUNT(*)::NUMERIC,
            4
        )
    END AS compliance_rate
FROM gold.pr_compliance;

CREATE OR REPLACE VIEW gold.violations_by_repository AS
SELECT
    organization,
    repository,
    COUNT(*) FILTER (WHERE NOT is_compliant)::BIGINT AS non_compliant_prs,
    COUNT(*) FILTER (
        WHERE NOT code_review_passed AND status_checks_passed
    )::BIGINT AS code_review_failures,
    COUNT(*) FILTER (
        WHERE code_review_passed AND NOT status_checks_passed
    )::BIGINT AS status_check_failures,
    COUNT(*) FILTER (
        WHERE NOT code_review_passed AND NOT status_checks_passed
    )::BIGINT AS both_failures
FROM gold.pr_compliance
GROUP BY organization, repository;
