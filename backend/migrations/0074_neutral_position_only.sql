ALTER TABLE neutral_grid_runs
    DROP CONSTRAINT neutral_grid_runs_status_check,
    ADD CONSTRAINT neutral_grid_runs_status_check CHECK (
        status IN ('STARTING','RUNNING','STOPPING','POSITION_ONLY','STOPPED','ERROR')
    ),
    ADD COLUMN exit_mode text NOT NULL DEFAULT 'CLOSE' CHECK (exit_mode IN ('CLOSE','KEEP_POSITION'));

CREATE UNIQUE INDEX grid_neutral_manual_margin_request
    ON grid_auto_margin_transfers (neutral_run_id, (facts->>'requestId'))
    WHERE neutral_run_id IS NOT NULL AND facts->>'source' = 'MANUAL';
