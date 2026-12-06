-- Neutral partial-fill closing slices (PARTIAL_SLICE_CLOSE_V1).
-- Additive only: existing rows keep slice=0 and NULL partial source/endpoint,
-- so their journal identity and uniqueness are unchanged.
ALTER TABLE neutral_grid_orders
    ADD COLUMN slice integer NOT NULL DEFAULT 0 CHECK (slice >= 0),
    ADD COLUMN partial_source_id uuid REFERENCES neutral_grid_orders(id),
    ADD COLUMN partial_endpoint numeric CHECK (partial_endpoint IS NULL OR partial_endpoint > 0),
    ADD CONSTRAINT neutral_partial_slice_pair CHECK (
        (partial_source_id IS NULL) = (partial_endpoint IS NULL));

ALTER TABLE neutral_grid_orders
    DROP CONSTRAINT neutral_grid_orders_run_id_interval_index_leg_attempt_key,
    ADD CONSTRAINT neutral_grid_orders_run_interval_leg_attempt_slice_key
        UNIQUE (run_id, interval_index, leg, attempt, slice);

-- One closing slice per cumulative executed endpoint of a source order:
-- a repeated reconciliation can never allocate the same units twice.
CREATE UNIQUE INDEX neutral_partial_slice_endpoint
    ON neutral_grid_orders(partial_source_id, partial_endpoint)
    WHERE partial_source_id IS NOT NULL;

-- Shared partial-fill rule (grid_partial_core): ordinary LONG cycles admitted
-- after the alignment also defer a part that would leave an
-- unsendable resting remainder. Existing cycles keep FALSE (legacy behaviour).
ALTER TABLE grid_run_symbols
    ADD COLUMN partial_remainder_guard boolean NOT NULL DEFAULT false;
