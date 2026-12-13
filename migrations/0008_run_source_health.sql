-- Health flags per source per run, measured on what the source returned before any filtering.
-- NULL on runs made before this migration. Apply once (ALTER is not idempotent).
ALTER TABLE run_sources ADD COLUMN returned INTEGER;
ALTER TABLE run_sources ADD COLUMN dated INTEGER;
ALTER TABLE run_sources ADD COLUMN engaged INTEGER;
