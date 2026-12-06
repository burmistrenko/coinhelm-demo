"""What to change when the LONG no-SELL stress fails in the calculation.

The calculation already refuses a LONG whose position would not survive the fall to the lowest
BUY without any SELL. The owner asked for the reason in numbers and for ways out: a wider step,
fewer BUY cells, or more money. Each way out is checked by the same calculation chain. Owner 22:22:
the exchange facts are the same for every variant, so they are read once (a read-only snapshot of
the client: every read is answered from memory after the first call) and the variants are pure
arithmetic on our side. Read only: no order, no transfer.
"""
from decimal import Decimal, ROUND_UP

STEP_FACTORS = (Decimal('1.25'), Decimal('1.5'), Decimal('2'), Decimal('2.5'), Decimal('3'))
MONEY_FACTORS = (Decimal('1.25'), Decimal('1.5'), Decimal('2'), Decimal('3'))


WRITES = ('place', 'cancel', 'set_', 'add_', 'reduce_', 'transfer', 'amend', 'create', 'close', 'submit')


class Snapshot:
    """Read-only memo of one exchange client for one calculation."""
    def __init__(self, client):
        self._client, self._memo, self.reads = client, {}, 0

    def __getattr__(self, name):
        value = getattr(self._client, name)
        if not callable(value):
            return value
        if name.startswith(WRITES):
            raise RuntimeError('Calculating the options sends no orders or transfers.')

        def call(*args, **kwargs):
            key = (name, repr(args), repr(sorted(kwargs.items())))
            if key not in self._memo:
                self.reads += 1
                self._memo[key] = value(*args, **kwargs)
            return self._memo[key]
        return call


def _variant(model, **changes):
    data = model.model_dump(by_alias=True)
    data.update(changes)
    return type(model).model_validate(data)


def _passes(private, config, row, facts, margin_mode, exchange):
    from .multi_grid import calculate_symbol
    from .grid_long_entry_risk import check_ladder
    from .grid_reserve_first import startup_total
    try:
        plan = calculate_symbol(config, row, facts)
        if not plan['normal'] or not plan.get('geometryParameters'):
            return None
        if plan.get('budgetAllocation') == 'BALANCED_SIDES_V1':
            from .grid_reserve_first import apply_long
            from .grid_budget_geometry import startup_projection
            plan = apply_long(private, config, row, facts, plan)
            buffer = Decimal(str(config.margin_buffer_usdt or 0))
            if buffer > 0 and plan.get('reserveFirst'):
                plan['reserveFirst'] = {**plan['reserveFirst'], 'marginBufferUsdt': str(buffer)}
            if exchange == 'BYBIT' and margin_mode != 'ISOLATED_MARGIN':
                return None
            startup_projection(private, plan, facts['instrument'])
        result = check_ladder(private, row.symbol.strip().upper(), facts['instrument'], entry=plan['centerPrice'],
                              initial_quantity=plan['initialMarketQty'],
                              buy_prices=list(reversed(plan['prices'][:plan['buyCells']])),
                              cell_quantity=plan['qtyPerCell'], taker=plan['takerFeeRate'], leverage=plan['leverage'],
                              startup_reserve=startup_total(plan.get('reserveFirst')))
        return plan if result['passes'] else None
    except Exception:
        return None


def suggest(private, config, row, facts, *, margin_mode, exchange, shortfall=None):
    """Return the first passing value for each way out (or None when none passes)."""
    private = Snapshot(private)
    out = {'step': None, 'buyCells': None, 'investmentUsdt': None, 'marginBufferUsdt': None, 'basis': 'SAME_CALCULATION_ONE_EXCHANGE_SNAPSHOT'}
    step = config.step_pct
    if step:
        for factor in STEP_FACTORS:
            value = (step * factor).quantize(Decimal('0.01'), rounding=ROUND_UP)
            plan = _passes(private, _variant(config, stepPct=str(value)), row, facts, margin_mode, exchange)
            if plan:
                out['step'] = {'stepPct': str(value), 'buyCells': plan['buyCells'], 'lowestBuy': plan['prices'][0]}
                break
    cells = config.buy_cells
    if cells and cells > 1:
        for value in range(cells - 1, 0, -1):
            plan = _passes(private, _variant(config, buyCells=value), row, facts, margin_mode, exchange)
            if plan:
                out['buyCells'] = {'buyCells': value, 'lowestBuy': plan['prices'][0]}
                break
    amount = Decimal(str(row.investment_usdt or 0))
    if amount > 0 and config.investment_mode == 'PER_SYMBOL':
        for factor in MONEY_FACTORS:
            value = (amount * factor / 10).to_integral_value(rounding=ROUND_UP) * 10
            plan = _passes(private, config, _variant(row, investmentUsdt=str(value)), facts, margin_mode, exchange)
            if plan:
                out['investmentUsdt'] = {'investmentUsdt': str(value), 'addUsdt': str(value - amount)}
                break
    if shortfall is not None and Decimal(str(shortfall)) > 0:
        # margin buffer over the grid — money into the position margin only.
        current = Decimal(str(config.margin_buffer_usdt or 0))
        need = Decimal(str(shortfall)).to_integral_value(rounding=ROUND_UP)
        for extra in (need, need * Decimal('1.5'), need * 2):
            value = (current + extra).to_integral_value(rounding=ROUND_UP)
            if _passes(private, _variant(config, marginBufferUsdt=str(value)), row, facts, margin_mode, exchange):
                out['marginBufferUsdt'] = {'marginBufferUsdt': str(value), 'addUsdt': str(value - current)}
                break
    out['exchangeReads'] = private.reads
    return out


def explain(result, suggestions):
    """Owner wording: why it fails, in numbers, and what to change."""
    lines = [f"Not enough collateral: {Decimal(str(result['requiredCollateralUsdt'])).quantize(Decimal('0.01'))} USDT needed, {Decimal(str(result['collateralUsdt'])).quantize(Decimal('0.01'))} USDT available, shortfall {result['additionalCollateralUsdt']} USDT."]
    ways = []
    if suggestions.get('step'):
        ways.append(f"step {suggestions['step']['stepPct']}%")
    if suggestions.get('buyCells'):
        ways.append(f"BUY cells {suggestions['buyCells']['buyCells']}")
    if suggestions.get('marginBufferUsdt'):
        ways.append(f"margin buffer over the grid {suggestions['marginBufferUsdt']['marginBufferUsdt']} USDT")
    if suggestions.get('investmentUsdt'):
        ways.append(f"budget {suggestions['investmentUsdt']['investmentUsdt']} USDT (+{suggestions['investmentUsdt']['addUsdt']})")
    lines.append('The calculation passes if you change one of: ' + '; '.join(ways) + '.' if ways
                 else 'None of the options (step up to ×3, fewer BUY, margin buffer, budget up to ×3) passes the calculation.')
    return ' '.join(lines)
