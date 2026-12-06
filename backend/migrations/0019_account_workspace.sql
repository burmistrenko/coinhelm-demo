-- Existing runs retain their exchange account. Only the UI context changes.
DROP INDEX grid_runs_one_active_per_user;
CREATE UNIQUE INDEX grid_runs_one_active_per_account
    ON grid_runs(exchange_connection_id)
    WHERE status IN ('STARTING', 'RUNNING', 'STOPPING');

CREATE UNIQUE INDEX exchange_connections_user_id_unique
    ON exchange_connections(user_id, id);

CREATE TABLE grid_account_configs (LIKE grid_configs INCLUDING DEFAULTS INCLUDING CONSTRAINTS);
ALTER TABLE grid_account_configs
    ADD COLUMN exchange_connection_id uuid NOT NULL,
    ADD PRIMARY KEY (user_id, exchange_connection_id),
    ADD FOREIGN KEY (user_id, exchange_connection_id)
        REFERENCES exchange_connections(user_id, id) ON DELETE RESTRICT;

CREATE TABLE grid_account_config_symbols (LIKE grid_config_symbols INCLUDING DEFAULTS INCLUDING CONSTRAINTS);
ALTER TABLE grid_account_config_symbols
    ADD COLUMN exchange_connection_id uuid NOT NULL,
    ADD PRIMARY KEY (user_id, exchange_connection_id, symbol),
    ADD UNIQUE (user_id, exchange_connection_id, display_order),
    ADD FOREIGN KEY (user_id, exchange_connection_id)
        REFERENCES grid_account_configs(user_id, exchange_connection_id) ON DELETE CASCADE;

-- Preserve the old settings only for their working/selected account. Other
-- accounts start with the existing application defaults, without copied fees.
CREATE TEMP TABLE grid_config_account_migration ON COMMIT DROP AS
SELECT c.user_id, COALESCE(
    (SELECT r.exchange_connection_id FROM grid_runs r
     WHERE r.user_id = c.user_id AND r.status IN ('STARTING', 'RUNNING', 'STOPPING')
     ORDER BY r.started_at DESC LIMIT 1),
    (SELECT s.exchange_connection_id FROM module_exchange_accounts s
     WHERE s.user_id = c.user_id AND s.module = 'GRID'),
    (SELECT a.id FROM exchange_connections a WHERE a.user_id = c.user_id
     ORDER BY a.created_at, a.id LIMIT 1)
) AS account_id
FROM grid_configs c;

INSERT INTO grid_account_configs
SELECT c.*, m.account_id FROM grid_configs c
JOIN grid_config_account_migration m ON m.user_id = c.user_id
WHERE m.account_id IS NOT NULL;

INSERT INTO grid_account_config_symbols
SELECT s.*, m.account_id FROM grid_config_symbols s
JOIN grid_config_account_migration m ON m.user_id = s.user_id
WHERE m.account_id IS NOT NULL;
