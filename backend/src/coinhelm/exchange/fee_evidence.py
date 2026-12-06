"""Account-scoped fee facts. No user tariff substitutes for missing evidence."""
from decimal import Decimal, InvalidOperation
from .bybit import BybitError


def decimal(value):
    try:
        v = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError('The exchange fee rate is unconfirmed.') from exc
    if not v.is_finite():
        raise ValueError('The exchange fee rate is unconfirmed.')
    return v


def observed_rates(rows, symbol=None):
    roles = {'maker': [], 'taker': []}
    for row in rows:
        if row.get('execType', 'Trade') != 'Trade' or (symbol and row.get('symbol') != symbol):
            continue
        role = row.get('isMaker')
        if role is True or str(role).lower() == 'true': role = 'maker'
        elif role is False or str(role).lower() == 'false': role = 'taker'
        else: continue
        try:
            raw = row.get('feeRate')
            asset = row.get('feeCurrency', row.get('commissionAsset'))
            quote = row.get('execValue', row.get('quoteQty'))
            fee = row.get('execFee', row.get('commission'))
            if asset == 'USDT' and quote not in (None, '') and fee not in (None, ''):
                notional = decimal(quote)
                if notional <= 0: continue
                rate = decimal(fee) / notional
                # Actual paid cash takes precedence over the displayed feeRate.
            elif raw not in (None, '') and asset in (None, '', 'USDT'):
                rate = decimal(raw)
            else: continue
            if not 0 <= rate < 1: continue
            roles[role].append((rate, str(row.get('symbol') or ''), str(row.get('execTime') or ''), str(row.get('execId') or row.get('id') or '')))
        except (ValueError, ArithmeticError):
            continue
    return roles


def lookup_fee(client, symbol, mode=None):
    """Prefer validated native tariffs; otherwise use maximum observed per role.

    History is the same authenticated account/environment. Cross-symbol fallback
    is disclosed and is a historical bound, never a claim about a future tariff.
    """
    evidence = {'makerRates': [], 'makerRatesPct': [], 'takerRates': [], 'takerRatesPct': []}
    try:
        rows = client.fee_rate(symbol).get('list') or []
        matches = [r for r in rows if r.get('symbol') == symbol]
        if len(matches) == 1:
            maker, taker = (decimal(matches[0].get(k)) for k in ('makerFeeRate', 'takerFeeRate'))
            if 0 <= maker < 1 and 0 <= taker < 1:
                return {**matches[0], 'makerFeeRate': str(maker), 'takerFeeRate': str(taker),
                        'source': 'NATIVE', 'sourceSymbol': symbol}, evidence
    except (BybitError, ValueError, KeyError, TypeError) as exc:
        if getattr(exc, "rate_limited", False): raise
        pass
    combined = []
    selected = {'maker': [], 'taker': []}
    for requested in (symbol, ''):
        # Binance has no account-wide execution-history endpoint. Never infer it.
        if not requested and getattr(client, 'exchange', 'BYBIT') == 'BINANCE': break
        try:
            result = client.execution_history(requested)
            combined.extend(result.get('list') or [])
        except (BybitError, AttributeError) as exc:
            if getattr(exc, "rate_limited", False): raise
            continue
        selected = observed_rates(combined, symbol) if requested else observed_rates(combined)
        for role in ('maker', 'taker'):
            rates = sorted({r[0] for r in selected[role]})
            evidence[role+'Rates'] = [str(v) for v in rates]
            evidence[role+'RatesPct'] = [format(v*100, 'f') for v in rates]
        if all(selected[role] for role in ('maker', 'taker')):
            bounds = {role: max(selected[role], key=lambda x: (x[0], x[2])) for role in ('maker', 'taker')}
            return dict(symbol=symbol, makerFeeRate=str(bounds['maker'][0]), takerFeeRate=str(bounds['taker'][0]),
                        source='EXECUTION_HISTORY_MAX', sourceSymbol=','.join(sorted({r[1] for r in bounds.values()})),
                        observedAt=max(r[2] for r in bounds.values()), evidence={role: dict(rate=str(v[0]),symbol=v[1],time=v[2],executionId=v[3]) for role,v in bounds.items()}), evidence
    return demo_fallback(client, symbol, mode, selected), evidence


# --- Demo fallback ------------------------------------------------------------
# Bybit Demo: no fee-rate endpoint (10001) and 7-day execution retention. A role the exchange
# does not confirm now is taken from the last rate the exchange confirmed for this account
# (table demo_fee_confirmed), and only without one from the default below. Live: never.
DEMO_DEFAULT = {'BYBIT': {'maker': Decimal('0.00022'), 'taker': Decimal('0.000605')}}


def bind_fee_store(client, database, row):
    if database is not None and {'id', 'exchange', 'trading_mode'} <= set(row.keys()):
        client._coinhelm_fee_store = (database, str(row['id']), row['exchange'], row['trading_mode'])
    return client


def _stored(database, account_id):
    try:
        with database.connect() as db:
            return db.execute('SELECT * FROM demo_fee_confirmed WHERE exchange_connection_id=%s', (account_id,)).fetchone()
    except Exception:
        return None  # table not migrated yet: default only


def demo_fallback(client, symbol, mode, selected):
    store = vars(client).get('_coinhelm_fee_store')
    if not store:
        return None
    database, account_id, exchange, account_mode = store
    if (mode or account_mode) != 'DEMO' or account_mode != 'DEMO':
        return None
    stored = _stored(database, account_id) or {}
    rates, sources = {}, {}
    for role in ('maker', 'taker'):
        if selected.get(role):
            rates[role] = max(r[0] for r in selected[role]); sources[role] = 'EXECUTION_HISTORY'
        elif stored.get(role + '_fee_rate') is not None:
            rates[role] = Decimal(str(stored[role + '_fee_rate']))
            sources[role] = 'DEMO_CONFIRMED:' + str(stored.get(role + '_confirmed_at') or '')[:19]
        elif role in DEMO_DEFAULT.get(exchange, {}):
            rates[role] = DEMO_DEFAULT[exchange][role]; sources[role] = 'DEMO_DEFAULT'
        else:
            return None
    source = 'DEMO_DEFAULT' if any(v == 'DEMO_DEFAULT' for v in sources.values()) else 'DEMO_CONFIRMED'
    return dict(symbol=symbol, makerFeeRate=str(rates['maker']), takerFeeRate=str(rates['taker']),
                source=source, sourceSymbol=symbol, roleSources=sources)


def _latest_rate(rows, symbol):
    best = {}
    for row in rows:
        if row.get('execType', 'Trade') != 'Trade' or row.get('symbol', symbol) != symbol:
            continue
        role = row.get('isMaker')
        role = 'maker' if role is True or str(role).lower() == 'true' else 'taker' if role is False or str(role).lower() == 'false' else None
        if not role:
            continue
        try:
            if row.get('feeRate') not in (None, '') and row.get('feeCurrency', 'USDT') in (None, '', 'USDT'):
                rate = decimal(row['feeRate'])
            else:
                asset = row.get('feeCurrency', row.get('commissionAsset'))
                quote, fee = row.get('execValue', row.get('quoteQty')), row.get('execFee', row.get('commission'))
                if asset != 'USDT' or quote in (None, '') or fee in (None, '') or decimal(quote) <= 0:
                    continue
                rate = (decimal(fee) / decimal(quote)).quantize(Decimal('0.00000001'))
        except (ValueError, ArithmeticError):
            continue
        if not 0 <= rate < 1:
            continue
        at = int(str(row.get('execTime') or row.get('time') or 0) or 0)
        if role not in best or at > best[role][1]:
            best[role] = (rate, at, str(row.get('execId') or row.get('id') or ''))
    return best


def remember_confirmed(database, account, client, symbols):
    """On archived closes (grid or calculator): keep the account's last confirmed Demo rates."""
    if account.get('trading_mode') != 'DEMO':
        return {}
    changed = {}
    for symbol in sorted(set(symbols)):
        latest = _latest_rate(client.execution_history(symbol).get('list') or [], symbol)
        for role, (rate, at, exec_id) in latest.items():
            current = (_stored(database, str(account['id'])) or {}).get(role + '_fee_rate')
            if current is not None and Decimal(str(current)) == rate:
                continue
            from psycopg.types.json import Jsonb
            from datetime import datetime, timezone
            when = datetime.fromtimestamp(at / 1000, timezone.utc) if at else datetime.now(timezone.utc)
            with database.connect() as db:
                db.execute(f'''INSERT INTO demo_fee_confirmed (exchange_connection_id,{role}_fee_rate,{role}_confirmed_at,{role}_evidence)
                    VALUES (%s,%s,%s,%s) ON CONFLICT (exchange_connection_id) DO UPDATE SET
                    {role}_fee_rate=excluded.{role}_fee_rate,{role}_confirmed_at=excluded.{role}_confirmed_at,
                    {role}_evidence=excluded.{role}_evidence,updated_at=now()''',
                    (str(account['id']), rate, when, Jsonb({'symbol': symbol, 'executionId': exec_id, 'execTime': at,
                                                           'previous': None if current is None else str(current)})))
            changed[role] = str(rate)
    return changed


def require_fee(client, symbol, mode=None):
    cache=vars(client).get('_coinhelm_current_fee',{})
    if (symbol,mode) in cache:return cache[(symbol,mode)]
    fee, _ = lookup_fee(client, symbol, mode)
    if fee is None:
        raise ValueError('The exchange and fill history did not confirm maker/taker rates. Calculation and new cells are blocked.')
    cache[(symbol,mode)]=fee
    client._coinhelm_current_fee=cache
    return fee
