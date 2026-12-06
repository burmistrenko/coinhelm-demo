ALTER TABLE grid_margin_returns
    ALTER COLUMN run_id DROP NOT NULL,
    ALTER COLUMN cycle_generation DROP NOT NULL,
    ADD COLUMN neutral_run_id uuid REFERENCES neutral_grid_runs(id),
    ADD CONSTRAINT grid_margin_return_owner CHECK (
        (run_id IS NOT NULL AND cycle_generation IS NOT NULL AND neutral_run_id IS NULL)
        OR (run_id IS NULL AND cycle_generation IS NULL AND neutral_run_id IS NOT NULL)
    );

CREATE UNIQUE INDEX grid_margin_return_neutral_pending ON grid_margin_returns(neutral_run_id)
    WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN') AND neutral_run_id IS NOT NULL;
CREATE INDEX grid_margin_return_neutral_history ON grid_margin_returns(neutral_run_id,created_at DESC)
    WHERE neutral_run_id IS NOT NULL;
