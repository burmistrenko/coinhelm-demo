"""Explicit manual Calculator collateral additions, durable before native send."""
from contextlib import contextmanager
from decimal import Decimal
from uuid import UUID
from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from .calculator_protection import _one_position
from .exchange.bybit import account_margin_mode
from .exchange.grid_margin import neutral_margin_collateral, number
from .grid_neutral_portfolio import spendable
from .multi_grid import _native_free_usdt

PENDING = {'SUBMITTING', 'ACCEPTED', 'UNCERTAIN'}


class MarginRequest(BaseModel):
    order_id: UUID = Field(alias='orderId')
    request_id: UUID = Field(alias='requestId')
    amount: Decimal = Field(alias='amountUsdt', gt=0, max_digits=28, decimal_places=8)
    position_key: dict[str, str] = Field(alias='positionKey')


def key(position):
    return {field: str(position.get(field)) for field in ('symbol', 'side', 'positionIdx', 'size', 'avgPrice', 'leverage')}


def facts(client, order):
    position = _one_position(client, order)
    if not order['symbol'].endswith('USDT') or any(number(position.get(field)) <= 0 for field in ('size','avgPrice','leverage')):
        raise ValueError('The parameters of the linear USDT position have not been confirmed.')
    mode = client.symbol_margin_mode(order['symbol']) if client.exchange == 'BINANCE' else account_margin_mode(client.account_info())
    if mode != 'ISOLATED_MARGIN':
        raise ValueError('Adding margin is available only for Isolated positions.')
    entry = next((r for r in client.order_history(order['symbol'], order['order_link_id']).get('list', [])
                  if r.get('orderLinkId') == order['order_link_id'] and str(r.get('orderId')) == str(order['exchange_order_id'])), {})
    if entry.get('orderStatus') not in {'Filled','Cancelled','PartiallyFilledCanceled'} or number(entry.get('cumExecQty')) < number(position['size']):
        raise ValueError('The position volume is not confirmed by the Calculator entry.')
    collateral = neutral_margin_collateral(client.exchange, position)
    return position, collateral


def confirmed(attempt, position, collateral):
    before = attempt['facts']
    if attempt['status'] != 'ACCEPTED' or key(position) != before['positionKey']:
        return False
    delta = collateral - number(before['collateralBefore'])
    # Existing shared native confirmation: collateral increase and favorable liq,
    # or exact amount with unchanged liq. Never infer acceptance from a timeout.
    old, new = number(before['liquidationBefore']), number(position.get('liqPrice'))
    direction = 1 if position['side'] == 'Sell' else -1
    progress = (new - old) * direction
    return old > 0 and new > 0 and delta > 0 and (progress > 0 or (progress == 0 and delta == attempt['amount_usdt']))


@contextmanager
def client_for(service, account, base, api_key, secret):
    with service._display_client(account, public=False, base_url=base, api_key=api_key, api_secret=secret,
            timeout_seconds=service._config.request_timeout_seconds, recv_window_ms=service._config.recv_window_ms) as client:
        yield client


def scope(database, service, user_id, order_id):
    account, base, api_key, secret = service._connection(user_id)
    with database.connect() as db:
        order = db.execute('SELECT * FROM calculator_orders WHERE id=%s AND user_id=%s AND exchange_connection_id=%s',
                           (order_id,user_id,account['id'])).fetchone()
    if not order or order['status'] != 'ACTIVE':
        raise ValueError('No active position was found on the selected account.')
    return account, base, api_key, secret, order


def latest(database, account_id, order_id):
    with database.connect() as db:
        return db.execute('SELECT * FROM calculator_margin_transfers WHERE exchange_connection_id=%s AND calculator_order_id=%s ORDER BY id DESC LIMIT 1',
                          (account_id,order_id)).fetchone()


def presentation(attempt):
    if not attempt:
        return None
    return dict(id=attempt['id'],status=attempt['status'],amountUsdt=str(attempt['amount_usdt']),error=attempt.get('error_text'))


def state(database, service, user_id, order_id):
    account, base, api_key, secret, order = scope(database,service,user_id,order_id)
    with client_for(service,account,base,api_key,secret) as client:
        position, collateral = facts(client,order)
        attempt = latest(database,account['id'],order_id)
        if attempt and confirmed(attempt,position,collateral):
            with database.connect() as db:
                db.execute("UPDATE calculator_margin_transfers SET status='CONFIRMED',facts=facts || %s,error_text=NULL,updated_at=now() WHERE id=%s AND status='ACCEPTED'",
                    (Jsonb({'collateralAfter':str(collateral),'liquidationAfter':str(position.get('liqPrice'))}),attempt['id']))
            attempt = {**attempt,'status':'CONFIRMED','error_text':None}
        free = _native_free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN')
        available = spendable(database,str(account['id']),free,ordinary=True,client=client)
    with database.connect() as db:
        pending = db.execute("SELECT id FROM calculator_margin_transfers WHERE exchange_connection_id=%s AND status IN ('SUBMITTING','ACCEPTED','UNCERTAIN') LIMIT 1",(account['id'],)).fetchone()
    return dict(orderId=str(order['id']),symbol=order['symbol'],positionKey=key(position),
        collateralUsdt=str(collateral),collateralLabel='Isolated wallet' if account['exchange']=='BINANCE' else 'Bybit Position Margin',
        availableUsdt=str(available) if available is not None else None,liquidationPrice=position.get('liqPrice'),
        canAdd=not pending and service._entry_enabled(account) and available is not None,
        transfer=presentation(attempt))


def add(database, service, user_id, payload):
    account, base, api_key, secret, order = scope(database,service,user_id,str(payload.order_id))
    if account['exchange'] == 'BYBIT' and payload.amount % Decimal('0.0001'):
        raise ValueError('For Bybit, enter the amount accurate to 0.0001 USDT.')
    if not service._entry_enabled(account):
        raise ValueError('LIVE trading is disabled or the account is not verified.')
    # Account advisory lock serializes requests, without retaining a row lock over HTTP.
    with database.connect() as guard:
        guard.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(account['id']),))
        with database.connect() as db:
            existing = db.execute('SELECT * FROM calculator_margin_transfers WHERE user_id=%s AND exchange_connection_id=%s AND request_id=%s',
                (user_id,account['id'],payload.request_id)).fetchone()
            if existing:
                if str(existing['calculator_order_id']) != str(payload.order_id) or existing['amount_usdt'] != payload.amount:
                    raise ValueError('The request ID has already been used for another top-up.')
                return presentation(existing)
            pending = db.execute("SELECT id FROM calculator_margin_transfers WHERE exchange_connection_id=%s AND status IN ('SUBMITTING','ACCEPTED','UNCERTAIN') LIMIT 1",(account['id'],)).fetchone()
            if pending:
                raise ValueError('The previous margin top-up is not yet confirmed. Resubmission is blocked.')
        with client_for(service,account,base,api_key,secret) as client:
            position, collateral = facts(client,order)
            if key(position) != payload.position_key:
                raise ValueError('The position has changed. Update your details before topping up.')
            free = _native_free_usdt(client.wallet_balance(),'ISOLATED_MARGIN')
            available = spendable(database,str(account['id']),free,ordinary=True,client=client)
            if available is None or payload.amount > available:
                raise ValueError('There are not enough confirmed free USDT taking into account Grid reserves.')
            if number(position.get('liqPrice')) <= 0:
                raise ValueError('The exchange did not confirm the liquidation price to reconcile the top-up.')
            service._require_entry_authority(user_id, account)
            with database.connect() as db:
                current=db.execute('SELECT status FROM calculator_orders WHERE id=%s',(payload.order_id,)).fetchone()
                if not current or current['status']!='ACTIVE':
                    raise ValueError('The position is already being closed or closed.')
                attempt=db.execute("""INSERT INTO calculator_margin_transfers
                    (user_id,exchange_connection_id,calculator_order_id,request_id,amount_usdt,status,facts)
                    VALUES (%s,%s,%s,%s,%s,'SUBMITTING',%s) RETURNING *""",
                    (user_id,account['id'],payload.order_id,payload.request_id,payload.amount,
                    Jsonb({'positionKey':key(position),'collateralBefore':str(collateral),'liquidationBefore':str(position.get('liqPrice'))}))).fetchone()
            status,error='ACCEPTED',None
            try:
                client.add_margin(order['symbol'],format(payload.amount,'f'))
            except Exception as exc:
                status='REJECTED' if getattr(exc,'rejected',False) else 'UNCERTAIN'
                error=str(exc)
            with database.connect() as db:
                db.execute('UPDATE calculator_margin_transfers SET status=%s,error_text=%s,updated_at=now() WHERE id=%s',
                           (status,error,attempt['id']))
            return presentation({**attempt,'status':status,'error_text':error})
