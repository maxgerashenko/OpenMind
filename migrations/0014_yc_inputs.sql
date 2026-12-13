-- Adds the four Y Combinator inputs to the Flow canvas (dataset -> input switches, on by default).
-- Same rows as the regenerated 0002; idempotent. Values are filled by the next crawl and by
-- `openmind backfill-inputs` (stored ideas and the companies already loaded).
INSERT OR IGNORE INTO flow_edges (from_type, from_id, to_type, to_id, active, origin, updated_at) VALUES ('dataset', 'signals', 'input', 'yc_companies', 1, 'seed', '2026-12-10T13:00:00+00:00');
INSERT OR IGNORE INTO flow_edges (from_type, from_id, to_type, to_id, active, origin, updated_at) VALUES ('dataset', 'signals', 'input', 'yc_survival', 1, 'seed', '2026-12-10T13:00:00+00:00');
INSERT OR IGNORE INTO flow_edges (from_type, from_id, to_type, to_id, active, origin, updated_at) VALUES ('dataset', 'signals', 'input', 'yc_recent', 1, 'seed', '2026-12-10T13:00:00+00:00');
INSERT OR IGNORE INTO flow_edges (from_type, from_id, to_type, to_id, active, origin, updated_at) VALUES ('dataset', 'signals', 'input', 'yc_team_size', 1, 'seed', '2026-12-10T13:00:00+00:00');
