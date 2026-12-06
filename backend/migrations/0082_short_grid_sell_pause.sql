ALTER TABLE neutral_grid_runs
    ADD COLUMN short_pause_origin text NOT NULL DEFAULT 'NONE' CHECK (short_pause_origin IN ('NONE','MANUAL','STREAK')),
    ADD COLUMN short_streak_state jsonb NOT NULL DEFAULT '{}';

ALTER TABLE neutral_grid_orders
    ADD COLUMN short_pause_cancel boolean NOT NULL DEFAULT false,
    ADD COLUMN short_pair_quantity numeric CHECK (short_pair_quantity > 0);
