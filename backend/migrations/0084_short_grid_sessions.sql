CREATE TABLE short_grid_sessions (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id),
    exchange_connection_id uuid NOT NULL REFERENCES exchange_connections(id),
    settings jsonb NOT NULL,
    protection jsonb NOT NULL DEFAULT '{}'
);
ALTER TABLE neutral_grid_runs ADD COLUMN short_session_id uuid REFERENCES short_grid_sessions(id);
CREATE INDEX neutral_grid_short_session ON neutral_grid_runs(short_session_id) WHERE short_session_id IS NOT NULL;
