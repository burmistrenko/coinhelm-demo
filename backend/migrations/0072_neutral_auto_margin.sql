ALTER TABLE neutral_grid_runs
    ADD COLUMN auto_margin_enabled boolean NOT NULL DEFAULT false,
    ADD COLUMN auto_margin_revision bigint NOT NULL DEFAULT 0,
    ADD COLUMN auto_margin_state jsonb;

-- Keep ordinary cycle identities and add a mutually exclusive Neutral scope.
ALTER TABLE grid_auto_margin_transfers
    ALTER COLUMN run_id DROP NOT NULL,
    ALTER COLUMN cycle_number DROP NOT NULL,
    ADD COLUMN neutral_run_id uuid REFERENCES neutral_grid_runs(id),
    ADD CONSTRAINT grid_auto_margin_transfer_scope CHECK (
        (run_id IS NOT NULL AND cycle_number IS NOT NULL AND neutral_run_id IS NULL)
        OR (run_id IS NULL AND cycle_number IS NULL AND neutral_run_id IS NOT NULL)
    );
CREATE UNIQUE INDEX grid_auto_margin_neutral_pending ON grid_auto_margin_transfers(neutral_run_id)
    WHERE status IN ('SUBMITTING','UNCERTAIN','ACCEPTED');
CREATE INDEX grid_auto_margin_neutral_history ON grid_auto_margin_transfers(neutral_run_id,id DESC)
    WHERE neutral_run_id IS NOT NULL;
