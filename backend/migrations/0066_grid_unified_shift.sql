-- Two independent background operations. A formerly disabled side must not
-- silently acquire permission when the two shift controls are combined.
UPDATE grid_run_symbols SET automation_controls=jsonb_build_object(
    'shift', automation_controls->'shift_buy'='true'::jsonb AND automation_controls->'shift_sell'='true'::jsonb,
    'extra_sell', automation_controls->'extra_sell'='true'::jsonb),
    automation_revision=automation_revision+1;
ALTER TABLE grid_run_symbols ALTER COLUMN automation_controls SET DEFAULT '{"shift":false,"extra_sell":false}';
ALTER TABLE grid_run_symbols ADD COLUMN grid_shift_state jsonb;
ALTER TABLE grid_orders ADD COLUMN shift_response_price numeric;
