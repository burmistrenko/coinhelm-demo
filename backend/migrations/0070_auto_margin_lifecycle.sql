-- Explicit incident repair: preserve already enabled protection on kept positions.
-- Never opt in an OFF flag, stale non-null generation, finished cycle, or a new position.
ALTER TABLE grid_run_symbols ADD COLUMN auto_margin_observation jsonb;
UPDATE grid_run_symbols s SET auto_margin_retained_generation=s.cycle_generation,
    auto_margin_revision=s.auto_margin_revision+1, auto_margin_observation=NULL,
    updated_at=now()
FROM grid_runs r WHERE r.id=s.run_id AND r.status='RUNNING'
    AND s.status='POSITION_ONLY' AND s.close_method='KEEP_POSITION'
    AND s.auto_margin_enabled AND s.auto_margin_retained_generation IS NULL;
