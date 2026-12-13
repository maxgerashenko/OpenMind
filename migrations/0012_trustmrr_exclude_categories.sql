-- TrustMRR: skip crypto-web3, content-creation, fintech, iot-hardware and no-code startups.
-- Only touches the config while it is still the 0011 seed value.
UPDATE sources SET config_json = '{"pages_per_run": 10, "on_sale_only": true, "exclude_categories": ["crypto-web3", "content-creation", "fintech", "iot-hardware", "no-code"]}'
 WHERE id = 'trustmrr' AND config_json = '{"pages_per_run": 10, "on_sale_only": true}';
