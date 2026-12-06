ALTER TABLE grid_run_symbols
    ADD COLUMN range_mode text,
    ADD COLUMN requested_range_pct numeric(20, 8),
    ADD COLUMN take_profit_buffer_pct numeric(20, 8),
    ADD COLUMN stop_loss_pct numeric(20, 8),
    ADD COLUMN tick_size numeric(38, 18);

UPDATE grid_run_symbols AS symbol
SET range_mode = config.range_mode,
    requested_range_pct = config.range_pct,
    take_profit_buffer_pct = config.take_profit_buffer_pct,
    stop_loss_pct = CASE
        WHEN config.stop_loss_enabled THEN
            COALESCE(
                (
                    SELECT configured.stop_loss_pct
                    FROM grid_config_symbols AS configured
                    WHERE configured.user_id = run.user_id
                      AND configured.symbol = symbol.symbol
                ),
                config.stop_loss_pct
            )
        ELSE NULL
    END
FROM grid_runs AS run
JOIN grid_configs AS config ON config.user_id = run.user_id
WHERE run.id = symbol.run_id;
