"""Internal conservative reservations; native wallet fields remain unmodified."""
from decimal import Decimal

ZERO = Decimal(0)


def amount(value):
    result = Decimal(str(value))
    if not result.is_finite() or result < ZERO:
        raise ValueError('The budget for the current grid has not been confirmed.')
    return result


def remaining(budget, symbol, committed):
    """A strategy's reservation is its planning
    budget minus what the exchange already holds for it, never below zero.
    Without an exact native fact the full budget stays reserved."""
    held = (committed or {}).get(symbol)
    if held is None:
        return budget
    return max(ZERO, budget - held)


def native_committed(client, symbols):
    """Fresh native per-symbol holdings (adapter strategy_commitment); any read
    failure keeps every budget fully reserved. Never cached across checks."""
    if client is None or not symbols:
        return {}
    reader = getattr(client, 'strategy_commitment', None)
    if reader is None:
        return {}
    try:
        facts = reader(sorted(set(symbols)))
    except Exception:
        return {}
    return {symbol: amount(value) for symbol, value in (facts or {}).items()}


def reserved(database, account_id, *, exclude_run=None, ordinary=False, client=None, exclude_symbol=None):
    """What the account's strategies keep for themselves (Neutral, LONG coins, Calculator, margin
    transfers in flight). One function for the check before entry, after entry and the Calculator
    (one engine). exclude_symbol=(run_id, symbol) leaves out the coin being checked."""
    with database.connect() as db:
        rows = db.execute("""SELECT id,symbol,plan FROM neutral_grid_runs
            WHERE exchange_connection_id=%s AND status<>'STOPPED'""", (account_id,)).fetchall()
        neutral = [r for r in rows if str(r['id']) != str(exclude_run)]
        ordinary_rows = db.execute("""SELECT s.run_id,s.symbol,s.status,s.investment_usdt FROM grid_run_symbols s
                JOIN grid_runs r ON r.id=s.run_id WHERE r.exchange_connection_id=%s
                AND r.status IN ('STARTING','RUNNING','STOPPING')
                AND s.status NOT IN ('STOPPED','STOPPED_BY_SL')""", (account_id,)).fetchall() if ordinary else []
        if exclude_symbol:
            ordinary_rows = [r for r in ordinary_rows
                             if not (str(r['run_id']) == str(exclude_symbol[0]) and r['symbol'] == exclude_symbol[1])]
        committed = native_committed(client, [r['symbol'] for r in neutral] + [r['symbol'] for r in ordinary_rows])
        # a LONG coin in ERROR that holds nothing on the exchange trades no more and reserves
        # nothing; with a position it keeps its reservation (its margin protection works).
        mode = db.execute('SELECT trading_mode FROM exchange_connections WHERE id=%s', (account_id,)).fetchone() if ordinary_rows else None
        if mode and mode['trading_mode'] in ('DEMO', 'LIVE'):  # Demo and Live
            ordinary_rows = [r for r in ordinary_rows
                             if not (r['status'] == 'ERROR' and committed.get(r['symbol']) == ZERO)]
        total = sum((remaining(amount(r['plan']['budget']), r['symbol'], committed) for r in neutral), ZERO)
        pending = db.execute("""
            SELECT m.amount_usdt FROM grid_auto_margin_transfers m
            JOIN neutral_grid_runs n ON n.id=m.neutral_run_id
            WHERE n.exchange_connection_id=%s AND m.status IN ('SUBMITTING','UNCERTAIN','ACCEPTED')
        """, (account_id,)).fetchall()
        total += sum((amount(row['amount_usdt']) for row in pending), ZERO)
        startup=db.execute("""SELECT amount_usdt FROM grid_startup_reserves
            WHERE exchange_connection_id=%s AND status IN ('SUBMITTING','UNCERTAIN','ACCEPTED')""",(account_id,)).fetchall()
        total+=sum((amount(r['amount_usdt']) for r in startup),ZERO)
        calculator_pending = db.execute("""SELECT amount_usdt FROM calculator_margin_transfers
            WHERE exchange_connection_id=%s AND status IN ('SUBMITTING','UNCERTAIN','ACCEPTED')""", (account_id,)).fetchall()
        total += sum((amount(row['amount_usdt']) for row in calculator_pending), ZERO)
        total += sum((remaining(amount(r['investment_usdt']), r['symbol'], committed) for r in ordinary_rows), ZERO)
    return total


def spendable(database, account_id, native_available, *, exclude_run=None, ordinary=False, client=None):
    if native_available is None:
        return None
    from .trading_budget import available_after_reservations
    return available_after_reservations(native_available, reserved(database, account_id, exclude_run=exclude_run, ordinary=ordinary, client=client))


def manual_margin_funds(database, account_id, run_id, symbol, native_available, *, client=None):
    """ordinary LONG manual add-margin, Demo callers only: native available USDT minus
    the existing shared reservation set, counted once. Own coin of this run is excluded; other coins
    of the same run, other LONG/SHORT/Neutral runs, the Calculator and in-flight transfers stay
    reserved. Missing scope, unknown wallet or a failed reserve read blocks; never a fabricated zero."""
    if database is None or not account_id or not run_id or not symbol:
        raise ValueError('Margin top-up blocked: the account, Grid session or coin for the reservation accounting is not confirmed.')
    if native_available is None:
        raise ValueError('Margin top-up blocked: the exchange did not confirm the free USDT.')
    try:
        reserve = reserved(database, str(account_id), ordinary=True, client=client,
                           exclude_symbol=(str(run_id), symbol))
    except Exception as exc:
        raise ValueError('Margin top-up blocked: the reservations of other strategies could not be read.') from exc
    from .trading_budget import available_after_reservations
    native = Decimal(str(native_available))
    return dict(nativeAvailableUsdt=native, reservedUsdt=reserve,
                availableUsdt=available_after_reservations(native, reserve))


def _readable_usdt(value):
    """Display only: exact value, no trailing fractional zeros, no exponent (1000 stays 1000,
    995.000000000000000000 -> 995, 0.0001 stays 0.0001). Never rounds; arithmetic is untouched."""
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    if not number.is_finite():
        return str(number)
    # Not Decimal.normalize(): it rounds to context precision (28 digits). Trimming the exact
    # fixed-point text keeps every significant digit.
    text = format(number, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return '0' if text in ('-0', '') else text


def require_manual_margin_amount(funds, requested):
    """Same comparison for the Demo quote, submit re-quote and the worker before native send."""
    requested = Decimal(str(requested))
    if not requested.is_finite() or requested <= ZERO:
        raise ValueError('Margin top-up blocked: the amount must be a finite positive number.')
    if requested > funds['availableUsdt']:
        raise ValueError(
            f"Insufficient funds after other strategies' reservations: available {_readable_usdt(funds['availableUsdt'])} USDT (free on the exchange {_readable_usdt(funds['nativeAvailableUsdt'])} − reserved {_readable_usdt(funds['reservedUsdt'])}), requested {_readable_usdt(requested)} USDT.")


def bind_wallet(client, database, account_id):
    """Worker-only metadata; Neutral obtains its own explicitly scoped proof."""
    client._coinhelm_portfolio_account_id = str(account_id)
    native_wallet = client.wallet_balance
    def wallet_balance():
        wallet = native_wallet()
        if getattr(client, '_neutral_portfolio_reader', False):
            return wallet
        return {**wallet, 'coinhelmNeutralReserveUsdt': str(reserved(database, account_id, client=client))}
    client.wallet_balance = wallet_balance
    return client


def claimed_symbols(database, account_id):
    with database.connect() as db:
        return {r['symbol'] for r in db.execute("SELECT symbol FROM neutral_grid_runs WHERE exchange_connection_id=%s AND status<>'STOPPED'", (account_id,)).fetchall()}
