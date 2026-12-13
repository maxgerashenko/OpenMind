-- Turns on the TrustMRR source (read through its official API; needs the TRUSTMRR_API_KEY secret) and sets
-- the progress-bar total. Idempotent: only changes the old "blocked" seed row while it is untouched.
-- Generated from TRUSTMRR_DESCRIPTION / TRUSTMRR_CONFIG in src/openmind/sources.py.
UPDATE sources SET description = 'Verified-revenue startup directory (about 14,000 startups), read through TrustMRR''s official API with an API key, under its acceptable-use policy: internal research only, never re-published, a slice of 600 startups per night at under 10 requests a minute. Listings are for-sale businesses (niche, price, revenue), not user pain posts: they are stored as raw signals but excluded from pain-point extraction.', enabled = 1, config_json = '{"pages_per_run": 60, "on_sale_only": false}'
 WHERE id = 'trustmrr' AND enabled = 0 AND config_json = '{}';
INSERT OR IGNORE INTO settings (key, value) VALUES ('estimated_total:trustmrr', '14030');
