-- Add required-check audit columns for existing gold databases.

ALTER TABLE gold.pr_compliance
    ADD COLUMN IF NOT EXISTS required_checks TEXT[] NOT NULL DEFAULT '{}';

ALTER TABLE gold.pr_compliance
    ADD COLUMN IF NOT EXISTS required_checks_source TEXT NOT NULL DEFAULT 'none';

ALTER TABLE gold.pr_compliance
    ALTER COLUMN required_checks DROP DEFAULT;

ALTER TABLE gold.pr_compliance
    ALTER COLUMN required_checks_source DROP DEFAULT;
