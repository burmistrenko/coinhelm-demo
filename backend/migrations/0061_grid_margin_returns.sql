CREATE TABLE grid_margin_returns (
 id uuid PRIMARY KEY, run_id uuid NOT NULL REFERENCES grid_runs(id), symbol text NOT NULL,
 cycle_generation uuid NOT NULL, status text NOT NULL,
 amount_usdt numeric NOT NULL CHECK(amount_usdt>=0), proof jsonb NOT NULL,
 sent_ms bigint, response jsonb, message text NOT NULL DEFAULT '',
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX grid_margin_return_pending ON grid_margin_returns(run_id,symbol)
 WHERE status IN ('SUBMITTING','ACCEPTED','UNCERTAIN');
