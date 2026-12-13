-- A short "why this source is not collecting" label per source, shown on the Flow chip and in the
-- source pane (GET /api/flow -> sources[].inactive_reason). The site shows it only while the source is
-- off, or on but with nothing collected / a failed last run, so the label may stay stored afterwards.
-- Apply once (ALTER is not idempotent); the UPDATEs can be re-run. Texts match INACTIVE_REASONS in
-- src/openmind/sources.py. Edit a row's inactive_reason to change a label; '' means no label.
ALTER TABLE sources ADD COLUMN inactive_reason TEXT NOT NULL DEFAULT '';
UPDATE sources SET inactive_reason = 'Waiting for Reddit API approval' WHERE id = 'reddit';
UPDATE sources SET inactive_reason = 'DuckDuckGo blocks automated requests' WHERE id = 'web';
UPDATE sources SET inactive_reason = 'No feeds added yet' WHERE id = 'rss';
UPDATE sources SET inactive_reason = 'Needs an account, no public API' WHERE id = 'acquire';
UPDATE sources SET inactive_reason = 'Terms forbid crawling without written permission' WHERE id = 'flippa';
UPDATE sources SET inactive_reason = 'Blocked by the site''s bot check' WHERE id = 'dealslide';
UPDATE sources SET inactive_reason = 'Blocked by the site''s bot check' WHERE id = 'bizbuysell';
UPDATE sources SET inactive_reason = 'Content is behind a login' WHERE id = 'starterstory';
-- Flippa's stored description still gave the old reason (JavaScript pages); the real block is its terms.
UPDATE sources SET description = 'Business marketplace. Not crawled: Flippa''s terms of service forbid robots, data mining and copying listings or prices without its written consent, even though robots.txt allows the pages.' WHERE id = 'flippa';
