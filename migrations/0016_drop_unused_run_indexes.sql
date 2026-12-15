-- Fewer D1 rows written per run. D1 counts every index entry as a written row, and nothing reads
-- these three "by run" indexes (the site and Worker look rows up by signal, idea or input id).
-- Dropping them cuts about a fifth of the rows each crawl writes. Safe to re-run.
DROP INDEX IF EXISTS idx_signal_inputs_run;
DROP INDEX IF EXISTS idx_idea_inputs_run;
DROP INDEX IF EXISTS idx_idea_matches_run;
