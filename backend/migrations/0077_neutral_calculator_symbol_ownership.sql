-- Keep both claim directions under the existing account lock.
CREATE OR REPLACE FUNCTION neutral_grid_account_fence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE account uuid;
BEGIN
 IF TG_TABLE_NAME='grid_run_symbols' THEN
   SELECT exchange_connection_id INTO account FROM grid_runs WHERE id=NEW.run_id;
 ELSE account=NEW.exchange_connection_id;
 END IF;
 IF account IS NOT NULL THEN
   PERFORM pg_advisory_xact_lock(hashtext(account::text));
   IF EXISTS(SELECT 1 FROM neutral_grid_runs n WHERE n.exchange_connection_id=account
       AND n.symbol=NEW.symbol AND n.status<>'STOPPED') THEN
     RAISE EXCEPTION 'Pair % is used by a Neutral Grid; choose another pair.', NEW.symbol;
   END IF;
 END IF;
 RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION neutral_grid_symbol_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' AND OLD.status<>'STOPPED' THEN RETURN NEW; END IF;
 PERFORM pg_advisory_xact_lock(hashtext(NEW.exchange_connection_id::text));
 IF EXISTS(SELECT 1 FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id
     WHERE r.exchange_connection_id=NEW.exchange_connection_id AND s.symbol=NEW.symbol
       AND s.status NOT IN ('STOPPED','STOPPED_BY_SL')) THEN
   RAISE EXCEPTION 'The coin already belongs to a regular Grid.';
 END IF;
 IF EXISTS(SELECT 1 FROM calculator_orders c WHERE c.exchange_connection_id=NEW.exchange_connection_id
     AND c.symbol=NEW.symbol
     AND c.status IN ('SUBMITTING','SUBMITTED','ENTRY_OPEN','ACTIVE','CLOSING_MANUAL','NEEDS_ATTENTION')) THEN
   RAISE EXCEPTION 'The % pair is occupied by the Calculator.', NEW.symbol;
 END IF;
 RETURN NEW;
END $$;
