-- Preparation only. No authorization/enabling endpoint or AUTO order producer.
ALTER TABLE grid_run_symbols ADD COLUMN cycle_generation uuid NOT NULL DEFAULT gen_random_uuid();
ALTER TABLE grid_run_symbols ADD COLUMN buy_policy_revision bigint NOT NULL DEFAULT 0;
ALTER TABLE grid_run_symbols ADD COLUMN buy_policy_applied_command_id bigint REFERENCES grid_commands(id);
ALTER TABLE grid_run_symbols ADD COLUMN buy_pause_origin text NOT NULL DEFAULT 'NONE'
    CHECK (buy_pause_origin IN ('NONE','MANUAL','AUTO'));
UPDATE grid_run_symbols SET buy_pause_origin='MANUAL' WHERE buy_paused;
ALTER TABLE grid_run_symbols ADD COLUMN auto_buy_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ADD COLUMN auto_buy_generation uuid;
ALTER TABLE grid_run_symbols ADD COLUMN regime_shadow_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE grid_run_symbols ADD COLUMN regime_config jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE grid_run_symbols ADD COLUMN regime_shadow_state jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE grid_commands ADD COLUMN policy_cycle_generation uuid;
ALTER TABLE grid_commands ADD COLUMN policy_revision bigint;
ALTER TABLE grid_commands ADD COLUMN policy_origin text NOT NULL DEFAULT 'MANUAL'
    CHECK (policy_origin IN ('MANUAL','AUTO'));

CREATE TABLE grid_regime_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id uuid NOT NULL,
    symbol text NOT NULL,
    cycle_generation uuid NOT NULL,
    policy_revision bigint NOT NULL,
    observed_bar bigint NOT NULL,
    config_hash text NOT NULL,
    detector_version text NOT NULL,
    event_type text NOT NULL,
    mode text NOT NULL CHECK (mode = 'SHADOW'),
    snapshot jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (run_id,symbol) REFERENCES grid_run_symbols(run_id,symbol),
    UNIQUE(run_id,symbol,cycle_generation,policy_revision,observed_bar,config_hash,event_type)
);

CREATE FUNCTION grid_regime_immutable_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Grid regime audit events are append-only';
END $$;
CREATE TRIGGER grid_regime_immutable_event BEFORE UPDATE OR DELETE ON grid_regime_events
    FOR EACH ROW EXECUTE FUNCTION grid_regime_immutable_event();

CREATE FUNCTION grid_regime_cycle_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.cycle_number IS DISTINCT FROM OLD.cycle_number OR
       (NEW.status='STARTING' AND OLD.status IN ('STOPPED','STOPPED_BY_SL','ERROR')) THEN
        NEW.cycle_generation=gen_random_uuid();
        NEW.buy_policy_revision=OLD.buy_policy_revision+1;
        NEW.buy_policy_applied_command_id=NULL;
        NEW.auto_buy_enabled=false;
        NEW.auto_buy_generation=NULL;
        NEW.regime_shadow_enabled=false;
        NEW.regime_shadow_state='{}'::jsonb;
    END IF;
    IF NEW.regime_config IS DISTINCT FROM OLD.regime_config THEN
        NEW.buy_policy_revision=GREATEST(NEW.buy_policy_revision,OLD.buy_policy_revision+1);
        NEW.regime_shadow_state='{}'::jsonb;
    END IF;
    IF NOT NEW.buy_paused THEN NEW.buy_pause_origin='NONE'; END IF;
    -- This release is shadow only. A subsequent separately approved migration
    -- must introduce one-cycle authorization before any AUTO actions exist.
    IF NEW.auto_buy_enabled THEN
        RAISE EXCEPTION 'AUTO order actions are not authorized in shadow release';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER grid_regime_cycle_fence BEFORE UPDATE ON grid_run_symbols
    FOR EACH ROW EXECUTE FUNCTION grid_regime_cycle_fence();

-- Pre-migration queued policy commands have no generation proof. Fail closed,
-- while the persisted PAUSING supervisor still reconciles any ongoing cancel.
UPDATE grid_commands SET status='ERROR', error_text='Policy generation changed; repeat manual request',
    processed_at=now() WHERE command IN ('PAUSE_BUYS','RESUME_BUYS') AND status='PENDING';
