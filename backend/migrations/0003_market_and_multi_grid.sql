CREATE TABLE market_analyses (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('NEWS', 'VOLATILITY')),
    title text NOT NULL,
    period text NOT NULL,
    exchange text NOT NULL,
    symbols text[] NOT NULL DEFAULT '{}',
    content text NOT NULL,
    sources jsonb NOT NULL DEFAULT '[]'::jsonb,
    model_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX market_analyses_user_created_idx
    ON market_analyses (user_id, created_at DESC);

CREATE TABLE grid_configs (
    user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    investment_mode text NOT NULL CHECK (investment_mode IN ('ALL', 'PER_SYMBOL')),
    shared_investment_usdt numeric(38, 18) NOT NULL DEFAULT 0,
    leverage numeric(20, 8) NOT NULL DEFAULT 10,
    grid_count integer NOT NULL DEFAULT 8 CHECK (grid_count BETWEEN 4 AND 40 AND grid_count % 2 = 0),
    range_mode text NOT NULL DEFAULT 'AUTO' CHECK (range_mode IN ('AUTO', 'MANUAL')),
    range_pct numeric(20, 8),
    min_net_profit_usdt numeric(38, 18) NOT NULL DEFAULT 0.10,
    take_profit_buffer_pct numeric(20, 8) NOT NULL DEFAULT 0.10,
    stop_loss_enabled boolean NOT NULL DEFAULT false,
    stop_loss_mode text NOT NULL DEFAULT 'ALL' CHECK (stop_loss_mode IN ('ALL', 'PER_SYMBOL')),
    stop_loss_pct numeric(20, 8),
    demo_maker_fee_pct numeric(20, 8),
    demo_taker_fee_pct numeric(20, 8),
    session_profit_protection_enabled boolean NOT NULL DEFAULT false,
    session_profit_activation_risk_pct numeric(20, 8) NOT NULL DEFAULT 20,
    session_profit_retain_peak_pct numeric(20, 8) NOT NULL DEFAULT 50,
    session_profit_max_giveback_risk_pct numeric(20, 8) NOT NULL DEFAULT 20,
    session_enough_profit_usdt numeric(38, 18),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE grid_config_symbols (
    user_id uuid NOT NULL REFERENCES grid_configs(user_id) ON DELETE CASCADE,
    symbol text NOT NULL,
    display_order integer NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    investment_usdt numeric(38, 18) NOT NULL DEFAULT 0,
    stop_loss_pct numeric(20, 8),
    PRIMARY KEY (user_id, symbol),
    UNIQUE (user_id, display_order)
);

CREATE TABLE grid_runs (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    exchange text NOT NULL,
    trading_mode text NOT NULL CHECK (trading_mode IN ('DEMO', 'LIVE')),
    status text NOT NULL CHECK (status IN ('STARTING', 'RUNNING', 'STOPPING', 'STOPPED', 'ERROR')),
    stop_requested boolean NOT NULL DEFAULT false,
    session_risk_usdt numeric(38, 18) NOT NULL DEFAULT 0,
    session_current_net_usdt numeric(38, 18),
    session_peak_net_usdt numeric(38, 18),
    session_floor_usdt numeric(38, 18),
    session_protection_armed boolean NOT NULL DEFAULT false,
    enough_profit_triggered boolean NOT NULL DEFAULT false,
    enough_profit_triggered_at timestamptz,
    error_text text,
    started_at timestamptz NOT NULL DEFAULT now(),
    stopped_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX grid_runs_one_active_per_user
    ON grid_runs(user_id)
    WHERE status IN ('STARTING', 'RUNNING', 'STOPPING');

CREATE INDEX grid_runs_user_started_idx
    ON grid_runs (user_id, started_at DESC);

CREATE TABLE grid_run_symbols (
    run_id uuid NOT NULL REFERENCES grid_runs(id) ON DELETE CASCADE,
    symbol text NOT NULL,
    status text NOT NULL,
    cycle_number integer NOT NULL DEFAULT 0,
    investment_usdt numeric(38, 18) NOT NULL,
    leverage numeric(20, 8) NOT NULL,
    grid_count integer NOT NULL,
    center_price numeric(38, 18) NOT NULL,
    lower_price numeric(38, 18) NOT NULL,
    upper_price numeric(38, 18) NOT NULL,
    step_pct numeric(20, 8) NOT NULL,
    quantity_per_cell numeric(38, 18) NOT NULL,
    initial_market_quantity numeric(38, 18) NOT NULL,
    take_profit_price numeric(38, 18) NOT NULL,
    stop_loss_price numeric(38, 18),
    maker_fee_rate numeric(20, 12) NOT NULL,
    taker_fee_rate numeric(20, 12) NOT NULL,
    min_net_profit_usdt numeric(38, 18) NOT NULL,
    planned_stop_loss_risk_usdt numeric(38, 18),
    completed_cells integer NOT NULL DEFAULT 0,
    grid_profit_usdt numeric(38, 18) NOT NULL DEFAULT 0,
    restart_count integer NOT NULL DEFAULT 0,
    final_close_order_id text,
    final_close_pnl_usdt numeric(38, 18),
    close_method text,
    error_text text,
    started_at timestamptz NOT NULL DEFAULT now(),
    stopped_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, symbol)
);

CREATE TABLE grid_levels (
    run_id uuid NOT NULL,
    symbol text NOT NULL,
    level_index integer NOT NULL,
    price numeric(38, 18) NOT NULL,
    PRIMARY KEY (run_id, symbol, level_index),
    FOREIGN KEY (run_id, symbol) REFERENCES grid_run_symbols(run_id, symbol) ON DELETE CASCADE
);

CREATE TABLE grid_orders (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL,
    symbol text NOT NULL,
    cycle_number integer NOT NULL,
    level_index integer,
    exchange_order_id text,
    order_link_id text NOT NULL UNIQUE,
    role text NOT NULL CHECK (role IN ('ENTRY', 'CELL_BUY', 'CELL_SELL', 'FINAL_CLOSE')),
    side text NOT NULL CHECK (side IN ('Buy', 'Sell')),
    order_type text NOT NULL CHECK (order_type IN ('Market', 'Limit')),
    price numeric(38, 18),
    quantity numeric(38, 18) NOT NULL,
    status text NOT NULL,
    reduce_only boolean NOT NULL DEFAULT false,
    post_only boolean NOT NULL DEFAULT false,
    paired_order_id uuid REFERENCES grid_orders(id),
    closed_pnl_usdt numeric(38, 18),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (run_id, symbol) REFERENCES grid_run_symbols(run_id, symbol) ON DELETE CASCADE
);

CREATE INDEX grid_orders_run_symbol_status_idx
    ON grid_orders (run_id, symbol, status);

CREATE TABLE grid_commands (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    run_id uuid REFERENCES grid_runs(id) ON DELETE CASCADE,
    command text NOT NULL,
    symbol text,
    amount_usdt numeric(38, 18),
    take_profit_price numeric(38, 18),
    stop_loss_price numeric(38, 18),
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'PROCESSING', 'DONE', 'ERROR')),
    error_text text,
    created_at timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz
);

CREATE INDEX grid_commands_pending_idx
    ON grid_commands (status, id)
    WHERE status = 'PENDING';

CREATE TABLE grid_worker_heartbeat (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    worker_id text NOT NULL,
    seen_at timestamptz NOT NULL DEFAULT now()
);
