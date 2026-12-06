ALTER TABLE grid_configs
    ADD COLUMN automation_controls jsonb NOT NULL DEFAULT '{"shift":false,"extra_sell":false}';
ALTER TABLE grid_account_configs
    ADD COLUMN automation_controls jsonb NOT NULL DEFAULT '{"shift":false,"extra_sell":false}';
