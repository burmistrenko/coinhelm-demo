-- Independent signed strategies may coexist only on different symbols.
DROP INDEX neutral_grid_account_owner;
CREATE UNIQUE INDEX neutral_grid_symbol_owner ON neutral_grid_runs(exchange_connection_id,symbol) WHERE status<>'STOPPED';

CREATE OR REPLACE FUNCTION neutral_grid_account_fence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE account uuid;
BEGIN
 IF TG_TABLE_NAME='grid_run_symbols' THEN
   SELECT exchange_connection_id INTO account FROM grid_runs WHERE id=NEW.run_id;
 ELSE account=NEW.exchange_connection_id;
 END IF;
 IF account IS NOT NULL THEN
   PERFORM pg_advisory_xact_lock(hashtext(account::text));
   IF EXISTS(SELECT 1 FROM neutral_grid_runs n WHERE n.exchange_connection_id=account AND n.status<>'STOPPED'
       AND (TG_TABLE_NAME='calculator_orders' OR n.symbol=NEW.symbol)) THEN
     RAISE EXCEPTION 'The coin is used by a Neutral Demo Grid; choose another coin. Calculator requires an account without Neutral.';
   END IF;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER neutral_grid_regular_fence ON grid_run_symbols;
CREATE TRIGGER neutral_grid_regular_fence BEFORE INSERT OR UPDATE OF status ON grid_run_symbols
 FOR EACH ROW WHEN (NEW.status NOT IN ('STOPPED','STOPPED_BY_SL')) EXECUTE FUNCTION neutral_grid_account_fence();

CREATE FUNCTION neutral_grid_symbol_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 -- Existing owners retain their claim; stopping must remain possible even if
 -- a historical ordinary ERROR row predates this migration.
 IF TG_OP='UPDATE' AND OLD.status<>'STOPPED' THEN RETURN NEW; END IF;
 PERFORM pg_advisory_xact_lock(hashtext(NEW.exchange_connection_id::text));
 IF EXISTS(SELECT 1 FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id
     WHERE r.exchange_connection_id=NEW.exchange_connection_id AND s.symbol=NEW.symbol
       AND s.status NOT IN ('STOPPED','STOPPED_BY_SL')) THEN
   RAISE EXCEPTION 'The coin already belongs to a regular Grid.';
 END IF;
 IF EXISTS(SELECT 1 FROM calculator_orders c WHERE c.exchange_connection_id=NEW.exchange_connection_id
     AND c.status IN ('SUBMITTING','SUBMITTED','ENTRY_OPEN','ACTIVE','CLOSING_MANUAL','NEEDS_ATTENTION')) THEN
   RAISE EXCEPTION 'The account is used by the Calculator. Running together with Neutral is not supported.';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER neutral_grid_symbol_fence BEFORE INSERT OR UPDATE OF status ON neutral_grid_runs
 FOR EACH ROW WHEN (NEW.status<>'STOPPED') EXECUTE FUNCTION neutral_grid_symbol_fence();
