-- Cross-run rule against repeats: one stored item per (source, external_id) for rows crawled from
-- 2026-12-13T12:00 on. Partial on purpose: the 5x repeats already stored (marketplace listings,
-- podcast episodes) are left untouched until Max decides whether to remove them.
CREATE UNIQUE INDEX IF NOT EXISTS idx_signals_source_ext_new
    ON signals(source, external_id) WHERE crawled_at >= '2026-12-13T12:00:00';
