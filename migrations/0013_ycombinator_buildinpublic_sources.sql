-- Turns on two directory sources (src/openmind/discovery/directories.py) and sets their progress-bar
-- totals. Both rows already existed as disabled placeholders, so they are updated, not re-inserted.
-- Idempotent. Texts match src/openmind/sources.py. Totals counted 2026-12-13: 6,416 companies in the
-- yc-oss file; 38 full pages of 24 plus 4 projects on Build in Public. Edit the settings to change a bar.
UPDATE sources SET description = 'Y Combinator''s public company directory (about 6,400 launched companies: one-liner, industry, batch, status, team size), read as one ready-made JSON file from the unofficial yc-oss mirror on GitHub, refreshed daily. ycombinator.com itself is never requested. Companies show what founders are building; they are not user pain posts: stored as raw signals, excluded from pain-point extraction.', url = 'https://github.com/yc-oss/api', enabled = 1, config_json = '{}'
 WHERE id = 'ycombinator';
UPDATE sources SET description = 'Maker projects from the #buildinpublic community (name, pitch, website, maker). Small and polite: 3 pages a night (the newest page plus two older ones), so the whole list of about 900 fills in over about three weeks. Makers presenting their own product, not user pain posts: stored as raw signals, excluded from pain-point extraction.', url = 'https://buildinpublic.com/projects', enabled = 1, config_json = '{"pages_per_run": 3}'
 WHERE id = 'buildinpublic';
INSERT OR IGNORE INTO settings (key, value) VALUES ('estimated_total:ycombinator', '6416');
INSERT OR IGNORE INTO settings (key, value) VALUES ('estimated_total:buildinpublic', '916');
