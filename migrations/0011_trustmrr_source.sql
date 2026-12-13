-- Turns on the TrustMRR source (read through its official API; needs the TrustMRR API key) and sets
-- the progress-bar total. Idempotent: only changes the old "blocked" seed row while it is untouched.
-- Small volume: for-sale startups only, 100 a night. Generated from src/openmind/sources.py.
UPDATE sources SET description = 'Startups listed for sale on TrustMRR (about 3,000 of 14,350), read through TrustMRR''s official API with an API key, under its acceptable-use policy: small volume, internal market signal only, never re-published, 100 startups a night at under 9 requests a minute. Listings are for-sale businesses (niche, price, revenue), not user pain posts: they are stored as raw signals but excluded from pain-point extraction.', enabled = 1, config_json = '{"pages_per_run": 10, "on_sale_only": true}'
 WHERE id = 'trustmrr' AND enabled = 0 AND config_json = '{}';
INSERT OR IGNORE INTO settings (key, value) VALUES ('estimated_total:trustmrr', '3000');
