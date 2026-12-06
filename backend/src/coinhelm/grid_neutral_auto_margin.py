"""Bind shared Grid margin protection to a signed Neutral position."""
from decimal import Decimal, InvalidOperation

from psycopg.types.json import Jsonb
from psycopg.errors import LockNotAvailable

from .exchange.grid_margin import neutral_margin_collateral
from .grid_auto_margin import TRIGGER_PCT, liquidation_facts, topup_quote
from .grid_neutral import entry_account, entry_enabled, native_position, require_entry
from .grid_neutral_portfolio import spendable
from .grid_operations import grid_operations
from .multi_grid import _free_usdt

PENDING = {'SUBMITTING', 'UNCERTAIN', 'ACCEPTED'}
EXACT_COLLATERAL_DELTA = 'EXACT_COLLATERAL_DELTA'


def set_policy(database, account, run_id, enabled, revision):
    if type(enabled) is not bool or type(revision) is not int:
        raise ValueError('Indicate the status and current version of auto-top-up.')
    with database.connect() as db:
        row = db.execute("""
            UPDATE neutral_grid_runs
            SET auto_margin_enabled=%s, auto_margin_revision=auto_margin_revision+1
            WHERE id=%s AND user_id=%s AND exchange_connection_id=%s
                AND status IN ('RUNNING','POSITION_ONLY') AND auto_margin_revision=%s
            RETURNING auto_margin_revision
        """, (enabled, run_id, account['user_id'], account['id'], revision)).fetchone()
        if not row:
            raise ValueError('The grid state has changed. Update your card.')
    return {'autoMarginRevision': row['auto_margin_revision']}


def position_key(position, orders):
    return {
        'side': position.get('side'),
        'positionIdx': str(position.get('positionIdx')),
        **{key: str(Decimal(str(position.get(key))).normalize()) for key in ('size', 'avgPrice', 'leverage')},
        'fills': sorted([str(order['id']), str(Decimal(str(order['executed_quantity'])).normalize())]
                        for order in orders if order['executed_quantity'] > 0),
    }


def _state(database, run, status, message, **facts):
    state = {'status': status, 'message': message, **facts}
    with database.connect() as db:
        db.execute("""
            UPDATE neutral_grid_runs SET auto_margin_state=%s
            WHERE id=%s AND auto_margin_revision=%s
              AND auto_margin_state IS DISTINCT FROM %s
        """, (Jsonb(state), run['id'], run['auto_margin_revision'], Jsonb(state)))


def _attempt(database, run_id):
    with database.connect() as db:
        return db.execute("""
            SELECT * FROM grid_auto_margin_transfers
            WHERE neutral_run_id=%s ORDER BY id DESC LIMIT 1
        """, (run_id,)).fetchone()


def _finish(database, attempt_id, status, error=None, *, proof=None):
    with database.connect() as db:
        db.execute("""
            UPDATE grid_auto_margin_transfers SET status=%s,error_text=%s,facts=facts || %s,updated_at=now()
            WHERE id=%s
        """, (status, error, Jsonb(proof or {}), attempt_id))


def _reconcile(database, run, attempt, position, orders):
    if attempt['status'] != 'ACCEPTED':
        _state(database, run, 'UNCERTAIN', 'The exchange\'s response requires verification. Repeated top-up is blocked.')
        return None
    facts = attempt['facts']
    try:
        _, liq, _, _ = liquidation_facts(position, allow_short=True)
        collateral = neutral_margin_collateral(run['exchange'], position)
        progress = (liq - Decimal(facts['liquidation'])) * facts['direction']
        collateral_delta = collateral - Decimal(facts['collateralBefore'])
        exact_delta = progress == 0 and collateral_delta == attempt['amount_usdt']
        from .grid_progressive_reserve import enabled as progressive
        if progressive(run['plan']) and facts.get('source')=='BUDGET_WINDOW' and (collateral_delta!=attempt['amount_usdt'] or progress<=0):
            return None
        if (position_key(position, orders) == facts['positionKey']
                and collateral_delta > 0 and (progress > 0 or exact_delta)):
            proof = {'confirmationBasis': EXACT_COLLATERAL_DELTA, 'collateralAfter': str(collateral)} if exact_delta else {}
            _finish(database, attempt['id'], 'CONFIRMED', proof=proof)
            return {**attempt, 'status': 'CONFIRMED', 'facts': {**facts, **proof}}
        if facts.get('source') in {'OPENING_FREEZE', 'NEUTRAL_RESERVE'} and position_key(position, orders) != facts['positionKey']:
            # Accepted protective transfer, then a closing fill changed the position:
            # the old comparison no longer applies. Release so closes are never held.
            proof = {'confirmationBasis': 'ACCEPTED_THEN_POSITION_CHANGED', 'collateralAfter': str(collateral)}
            _finish(database, attempt['id'], 'CONFIRMED', proof=proof)
            return {**attempt, 'status': 'CONFIRMED', 'facts': {**facts, **proof}}
    except (ValueError, InvalidOperation, TypeError):
        pass
    _state(database, run, 'VERIFYING', 'The exchange accepted the top-up. We check the collateral and the liquidation price.',
           **{key: facts[key] for key in ('positionKey', 'targetDistancePct') if key in facts})
    return None


PROTECTED_STATUSES = {'RUNNING', 'POSITION_ONLY', 'ERROR', 'STOPPING'}


def supervise(database, client, run, position, orders):
    """Return whether the tick may continue placing new cells."""
    attempt = _attempt(database, run['id'])
    if attempt and attempt['status'] in PENDING:
        attempt = _reconcile(database, run, attempt, position, orders)
        if not attempt:
            return False
        facts = attempt['facts']
        confirmed = {key: facts[key] for key in ('positionKey', 'targetDistancePct') if key in facts}
        if 'targetDistancePct' in confirmed:
            run = {**run, 'auto_margin_state': confirmed}
        _state(database, run, 'CONFIRMED', 'Margin top-up confirmed.', **confirmed)
    from .grid_progressive_reserve import enabled as progressive
    if progressive(run['plan']) and run['status']=='RUNNING':return True
    # money protection
    # runs in every status that still holds a position, ERROR and STOPPING included.
    if (not run['auto_margin_enabled'] or run['status'] not in PROTECTED_STATUSES
            or not entry_enabled(run)):
        return True
    if Decimal(str(position.get('size') or '0')) == 0:
        _state(database, run, 'IDLE', 'We are expecting an open position.')
        return True
    try:
        return _protect(database, client, run, position, orders, attempt)
    except (ValueError, InvalidOperation, TypeError) as exc:
        previous = run.get('auto_margin_state') or {}
        _state(database, run, 'BLOCKED', str(exc), **{
            k: previous[k] for k in ('positionKey', 'targetDistancePct') if k in previous})
        return True


def _protect(database, client, run, position, orders, last):
    _, liq, _, distance = liquidation_facts(position, allow_short=True)
    key = position_key(position, orders)
    previous = run.get('auto_margin_state') or {}
    target_pct = previous.get('targetDistancePct') if previous.get('positionKey') == key else None
    if target_pct is not None and distance >= Decimal(target_pct):
        _state(database, run, 'DONE', f'Target confirmed. buffer {distance:.2f}%.')
        return True
    if target_pct is None and distance >= TRIGGER_PCT:
        _state(database, run, 'IDLE', f'Waiting for distance to liquidation below {TRIGGER_PCT}%.')
        return True
    held_liq = None
    if (last and last['status'] == 'CONFIRMED' and last['facts'].get('confirmationBasis') == EXACT_COLLATERAL_DELTA
            and last['facts']['positionKey'] == key):
        held_liq = Decimal(last['facts']['liquidation'])
        if liq == held_liq:
            _state(database, run, 'CONFIRMED', 'Margin added. Repeated auto-top-up is waiting for the liquidation price to be updated.',
                   positionKey=key, targetDistancePct=target_pct)
            return True

    # Serialize the funds read and intent claim with other Neutral protections.
    # The transaction commits before the non-idempotent native write.
    with database.connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(run['exchange_connection_id']),))
        if grid_operations(database, str(run['user_id']), str(run['exchange_connection_id'])):
            _state(database, run, 'BLOCKED', 'We are waiting for the account operation to complete.',
                   positionKey=key, targetDistancePct=target_pct)
            return False
        admission = client.neutral_admission(run['symbol'])
        if (admission.get('openingAllowed') is not True or admission.get('marginMode') != 'ISOLATED_MARGIN'
                or Decimal(str(admission.get('leverage'))) != Decimal(run['plan']['leverage'])):
            raise ValueError('The exchange did not confirm Isolated, One-way and preserved leverage.')
        # Keep the complete planning budget of this run as well as the others.
        available = spendable(database, run['exchange_connection_id'],
                              _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN'), ordinary=True,client=client)
        if available is None:
            raise ValueError('The exchange has not confirmed free USDT.')
        rows = client.neutral_position(run['symbol']).get('list') or []
        if len(rows) != 1 or rows[0].get('symbol') != run['symbol'] or position_key(rows[0], orders) != key:
            raise ValueError('Position changed before top-up. We are waiting for reconciliation.')
        fresh = rows[0]
        mark, liq, _, distance = liquidation_facts(fresh, allow_short=True)
        if liq == held_liq:
            return True
        direction = 1 if fresh['side'] == 'Sell' else -1
        if target_pct is None and distance >= TRIGGER_PCT:
            return True
        if target_pct is not None and distance >= Decimal(target_pct):
            _state(database, run, 'DONE', f'Target confirmed. buffer {distance:.2f}%.')
            return True
        target_pct = target_pct or str(distance * 2)
        target = mark * (1 + direction * Decimal(target_pct) / 100)
        quote = topup_quote(fresh, available, target, allow_short=True)
        proof = {'positionKey': key, 'targetDistancePct': target_pct}
        if Decimal(quote['amountUsdt']) <= 0:
            _state(database, run, 'NO_FUNDS', 'There are no free USDT after grid reserves.', **proof)
            return True
        facts = {**quote, **proof, 'direction': direction,
                 'collateralBefore': str(neutral_margin_collateral(run['exchange'], fresh)),
                 'revision': run['auto_margin_revision']}
        if (last and last['status'] == 'REJECTED' and last['facts'].get('source') != 'MANUAL' and last['facts']['positionKey'] == key
                and last['facts']['revision'] == run['auto_margin_revision']):
            _state(database, run, 'BLOCKED', 'The exchange rejected the margin top-up. Check the position parameters.', **proof)
            return True
        policy = db.execute("""
            SELECT auto_margin_enabled,auto_margin_revision,status FROM neutral_grid_runs
            WHERE id=%s FOR UPDATE
        """, (run['id'],)).fetchone()
        if (not policy or not policy['auto_margin_enabled'] or policy['status'] not in {'RUNNING', 'POSITION_ONLY'}
                or policy['auto_margin_revision'] != run['auto_margin_revision']
                or not entry_enabled(entry_account(db, run['exchange_connection_id']))):
            return True
        claimed = db.execute("""
            INSERT INTO grid_auto_margin_transfers(neutral_run_id,symbol,status,amount_usdt,facts)
            VALUES (%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id
        """, (run['id'], run['symbol'], quote['amountUsdt'], Jsonb(facts))).fetchone()
        if not claimed:
            return False
        db.execute('UPDATE neutral_grid_runs SET auto_margin_state=%s WHERE id=%s', (
            Jsonb({'status': 'VERIFYING', 'message': 'We are waiting for confirmation of top-up.', **proof}), run['id']))
    _submit(database, client, run, claimed['id'], quote['amountUsdt'], proof)
    return False


def _submit(database, client, run, attempt_id, amount, proof):
    try:
        client.add_margin(run['symbol'], amount)
    except Exception as exc:
        rejected = getattr(exc, 'rejected', False)
        status = 'REJECTED' if rejected else 'UNCERTAIN'
        _finish(database, attempt_id, status, str(exc))
        _state(database, run, 'BLOCKED' if rejected else 'UNCERTAIN', str(exc), **proof)
        return status
    _finish(database, attempt_id, 'ACCEPTED')
    return 'ACCEPTED'


def manual_add(worker, account, request):
    database = worker.database
    try:
        with database.connect() as lock:
            lock.execute("SET LOCAL lock_timeout='5s'")
            lock.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(request.run_id),))
            run = lock.execute("""
                SELECT * FROM neutral_grid_runs WHERE id=%s AND exchange_connection_id=%s AND user_id=%s
            """, (request.run_id, account['id'], account['user_id'])).fetchone()
            if not run:
                raise ValueError('A valid neutral grid was not found on the selected account.')
            previous = lock.execute("""
                SELECT status,amount_usdt FROM grid_auto_margin_transfers WHERE neutral_run_id=%s
                  AND facts->>'source'='MANUAL' AND facts->>'requestId'=%s
            """, (run['id'], str(request.request_id))).fetchone()
            if previous:
                if previous['amount_usdt'] != request.amount_usdt:
                    raise ValueError('The top-up request already contains a different amount.')
                return {'status': previous['status']}
            if run['status'] not in {'RUNNING','POSITION_ONLY'}:
                raise ValueError('Margin top-up is available for an active or retained position.')
            with worker._client(str(account['user_id']), connection_id=str(account['id'])) as client:
                client.assert_neutral_environment(account['trading_mode'])
                client._neutral_portfolio_reader = True
                return _claim_manual(database, client, account, run, request)
    except LockNotAvailable as exc:
        raise ValueError('The grid performs the operation. Repeat after checking.') from exc


def _claim_manual(database, client, account, run, request):
    symbol = run['symbol']
    amount = request.amount_usdt
    with database.connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(account['id']),))
        require_entry(entry_account(db, account['id']))
        if grid_operations(database, str(account['user_id']), str(account['id'])):
            raise ValueError('Wait for confirmation of the current account transaction.')
        admission = client.neutral_admission(symbol)
        if admission.get('openingAllowed') is not True or admission.get('marginMode') != 'ISOLATED_MARGIN':
            raise ValueError('The exchange has not confirmed Isolated and One-way.')
        available = spendable(database, account['id'], _free_usdt(client.wallet_balance(), 'ISOLATED_MARGIN'), ordinary=True,client=client)
        if available is None or amount > available:
            raise ValueError('There are not enough confirmed free USDT after grid reserves.')
        orders = db.execute('SELECT * FROM neutral_grid_orders WHERE run_id=%s', (run['id'],)).fetchall()
        owned = {(str(o['exchange_order_id']), o['order_link_id']) for o in orders if o['exchange_order_id']}
        opened = client.neutral_open_orders(symbol)['list']
        if (any(o['status'] in {'SENT', 'UNCERTAIN'} for o in orders) or
                any((str(o.get('orderId')), o.get('orderLinkId')) not in owned for o in opened)):
            raise ValueError('We are waiting for confirmation of orders for this grid.')
        position, qty = native_position(client, symbol)
        expected = sum((o['executed_quantity'] if o['side'] == 'Buy' else -o['executed_quantity'] for o in orders), Decimal(0))
        if qty != expected or qty == 0:
            raise ValueError('We need a confirmed open position of this grid.')
        _, liq, _, _ = liquidation_facts(position, allow_short=True)
        key = position_key(position, orders)
        collateral = neutral_margin_collateral(account['exchange'], position)
        require_entry(entry_account(db, account['id']))
        fresh = db.execute("SELECT status FROM neutral_grid_runs WHERE id=%s FOR UPDATE", (run['id'],)).fetchone()
        if fresh['status'] not in {'RUNNING', 'POSITION_ONLY'}:
            raise ValueError('The grid is already finishing its work.')
        facts = {'source': 'MANUAL', 'requestId': str(request.request_id), 'positionKey': key, 'liquidation': str(liq), 'direction': -1 if qty > 0 else 1,
                 'collateralBefore': str(collateral), 'revision': run['auto_margin_revision']}
        attempt = db.execute("""
            INSERT INTO grid_auto_margin_transfers(neutral_run_id,symbol,status,amount_usdt,facts)
            VALUES (%s,%s,'SUBMITTING',%s,%s) ON CONFLICT DO NOTHING RETURNING id
        """, (run['id'], symbol, amount, Jsonb(facts))).fetchone()
        if not attempt:
            raise ValueError('We are waiting for confirmation of the previous top-up.')
    status = _submit(database, client, run, attempt['id'], format(amount, 'f'), {})
    return {'status': status}
