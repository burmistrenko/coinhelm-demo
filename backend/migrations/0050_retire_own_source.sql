-- Retires source-only SELL admission. Historical orders,
-- completed snapshots, native identities and operation journals stay intact.
UPDATE grid_config_symbols SET sell_strategy='POSITION_AVERAGE' WHERE sell_strategy='OWN_SOURCE';
UPDATE grid_account_config_symbols SET sell_strategy='POSITION_AVERAGE' WHERE sell_strategy='OWN_SOURCE';
ALTER TABLE grid_config_symbols ADD CONSTRAINT grid_config_average_only CHECK (sell_strategy='POSITION_AVERAGE');
ALTER TABLE grid_account_config_symbols ADD CONSTRAINT grid_account_config_average_only CHECK (sell_strategy='POSITION_AVERAGE');

UPDATE grid_run_symbols SET sell_strategy='POSITION_AVERAGE',
    average_sell_reprice_enabled=true,updated_at=now()
WHERE sell_strategy='OWN_SOURCE'
  AND status IN ('STARTING','RUNNING','POSITION_ONLY','STOPPING','RESTARTING','ERROR');
-- Saved runtime overrides must remain loadable with the single-policy model.
-- Archived plan snapshots and terminal symbol policy metadata are not rewritten.
UPDATE grid_run_symbols s SET config_override=jsonb_set(s.config_override,'{symbols}',
    (SELECT jsonb_agg(item || '{"sellStrategy":"POSITION_AVERAGE"}'::jsonb ORDER BY ord)
     FROM jsonb_array_elements(s.config_override->'symbols') WITH ORDINALITY AS v(item,ord)))
WHERE jsonb_typeof(s.config_override->'symbols')='array'
  AND jsonb_array_length(s.config_override->'symbols')>0;

UPDATE grid_run_symbols s SET buy_trailing_enabled=true,
    average_sell_reprice_enabled=true,average_sell_basis_enabled=true,
    buy_reentry_enabled=true,adaptive_ladder_enabled=true
FROM grid_runs r WHERE r.id=s.run_id AND r.exchange='BINANCE'
  AND s.sell_strategy='POSITION_AVERAGE' AND s.geometry_parameters IS NOT NULL
  AND s.status IN ('STARTING','RUNNING','RESTARTING');
