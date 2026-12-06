-- Same neutral engine/account lease for both supported Demo adapters.
CREATE OR REPLACE FUNCTION neutral_grid_account_fence() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE account uuid;
BEGIN
 IF TG_TABLE_NAME='grid_run_symbols' THEN
   SELECT exchange_connection_id INTO account FROM grid_runs WHERE id=NEW.run_id;
 ELSE account=NEW.exchange_connection_id;
 END IF;
 IF account IS NOT NULL AND EXISTS(SELECT 1 FROM exchange_connections WHERE id=account AND exchange IN ('BYBIT','BINANCE') AND trading_mode='DEMO') THEN
   PERFORM pg_advisory_xact_lock(hashtext(account::text));
   IF EXISTS(SELECT 1 FROM neutral_grid_runs WHERE exchange_connection_id=account AND status<>'STOPPED') THEN
     RAISE EXCEPTION 'The account is used by a Neutral Demo Grid. Stop it first.';
   END IF;
 END IF;
 RETURN NEW;
END $$;
