-- Turns on the AppAcquire crawler (src/openmind/discovery/marketplaces.py, AppAcquireCrawler).
-- The row already existed as a disabled "blocked" placeholder, so it is updated, not re-inserted.
-- Idempotent. Also sets the bar total (185 apps, from the 2026-12-13 source analysis); the bar reads
-- settings key estimated_total:<source id> (PR 60), and the number can be edited later.
INSERT OR IGNORE INTO sources (id, name, description, url, enabled, config_json, created_at) VALUES ('appacquire', 'AppAcquire', 'x', 'https://appacquire.com/apps', 1, '{}', '2026-12-10T10:30:00+00:00');
UPDATE sources SET
  description = 'iOS and Android apps for sale (price, monthly revenue, downloads, platform, category, listed date). robots.txt allows crawling; one request reads the whole catalogue. Listings are for-sale businesses (niche, price, revenue), not user pain posts: they are stored as raw signals but excluded from pain-point extraction.',
  url = 'https://appacquire.com/apps',
  enabled = 1
WHERE id = 'appacquire';
INSERT OR IGNORE INTO settings (key, value) VALUES ('estimated_total:appacquire', '185');
