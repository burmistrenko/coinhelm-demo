ALTER TABLE neutral_grid_runs
    DROP CONSTRAINT neutral_grid_runs_status_check,
    ADD CONSTRAINT neutral_grid_runs_status_check CHECK (
        status IN ('STARTING','RUNNING','STOPPING','POSITION_ONLY','STOPPED','ERROR')
        OR (status='RESTARTING' AND (plan->>'gridType'='SHORT') IS TRUE)
    ),
    ADD COLUMN short_previous_run_id uuid UNIQUE REFERENCES neutral_grid_runs(id),
    ADD COLUMN short_cycle_number integer NOT NULL DEFAULT 0 CHECK (short_cycle_number >= 0),
    ADD COLUMN short_cycle_closed_at timestamptz,
    ADD COLUMN short_stop_after_cycle boolean NOT NULL DEFAULT false,
    ADD COLUMN short_restart_requested boolean NOT NULL DEFAULT false;
