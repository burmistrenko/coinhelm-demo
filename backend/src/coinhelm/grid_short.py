"""SHORT planning on the shared signed Grid lifecycle."""

from .exchange.binance_futures import instrument_blockers
from .multi_grid import _decimal, _planned_stop_risk, _snap_down, _snap_up, _text, default_config


class ClosingPlacementError(ValueError):
    """Safe user-facing placement evidence, including explicit derived bounds."""


def closing_error_detail(exc):
    return str(exc) if isinstance(exc,ClosingPlacementError) or getattr(exc, 'show_detail', False) else str(exc).split('\n')[0]


def is_short(plan):
    return plan.get('gridType') == 'SHORT'


def next_cycle_allowed(run):
    # Older SHORT plans had a single cycle and carry no restart authorization.
    maximum = run['plan']['config'].get('maxCycles', 1)
    return (not run['short_stop_after_cycle'] and run['short_pause_origin'] != 'MANUAL'
            and (maximum is None or run['short_cycle_number'] + 1 < maximum))


def automatic_take_profit(prices, tick, buffer="0.10"):
    buffer = _decimal(buffer, 'Take Profit buffer')
    return _snap_down(_decimal(prices[0], 'lower boundary') * (1 - buffer / 100), tick)


def take_profit_reference(plan):
    return _decimal(plan['takeProfitReferencePrice'],'last BUY') if plan.get('takeProfitReference')=='LAST_BUY' else None


def short_exit_prices(entry, tick, take_profit, stop_loss, *, automatic_tp=None, tp_reference=None):
    return (
        _snap_down((tp_reference if tp_reference is not None else entry) * (1 - take_profit / 100), tick) if take_profit is not None else automatic_tp,
        _snap_up(entry * (1 + stop_loss / 100), tick) if stop_loss is not None else None,
    )


def validate_short_exits(entry, tick, prices, take_profit, stop_loss, *, automatic_tp=None, native_residual=False, tp_reference=None, native_tp_reference=None):
    tp, sl = short_exit_prices(entry, tick, take_profit, stop_loss, automatic_tp=automatic_tp,tp_reference=tp_reference)
    # Explicit position-relative edits have already bound the reviewed native
    # average/quantity. Keep the first-entry basis for SL and legacy/setup TP.
    bound = _decimal(native_tp_reference, 'average position price') if native_residual and native_tp_reference is not None else entry if native_residual else _decimal(prices[0], 'lower boundary')
    if tp is None or not 0 < tp < bound:
        if native_residual:
            if native_tp_reference is not None:
                raise ValueError('The TP of the SHORT balance must be above zero and below the confirmed average price of the position.')
            raise ValueError('The TP of the SHORT balance must be above zero and below the price of the first SELL.')
        if take_profit is not None and tp is not None and 0 < tp < entry:
            from decimal import Decimal
            lower=[_decimal(p,'BUY') for p in prices if _decimal(p,'BUY')<entry]
            lowest=min(lower)
            depth=((entry-lowest)/entry*100).quantize(Decimal('.0001'))
            above=sum(p>tp for p in lower)
            show=lambda value:_text(value).replace('.',',')
            raise ClosingPlacementError(
                f'Take Profit {show(take_profit)}% is located inside the BUY ladder. You specified TP {show(tp)} USDT. The last BUY cell is {show(lowest)} USDT (about {show(depth)}% below the entry). For SHORT, TP must be lower than all starting BUY orders. Above this TP are {above} of {len(lower)} BUY cells. Change the number of BUY cells, step or TP and repeat the calculation. The values ​​have not been changed.')
        raise ValueError('The overall TP for SHORT must be above zero and below all initial BUY orders.')
    if sl is not None and sl <= _decimal(prices[-1], 'upper boundary'):
        raise ValueError('Stop Loss for SHORT must be higher than all starting SELL orders.')


def _plan_short_full(config, instrument, ticker, fee, available, *, fill_price=None, fixed_qty=None,
               held_quantity=None, protection_entry=None, protection_take_profit=None, protection_tp_reference=None,
               confirmed_fill=False):
    if confirmed_fill and (fill_price is None or fixed_qty is None or held_quantity is not None):
        raise ValueError('To activate, you need a confirmed price and a constant execution volume.')
    from .grid_tp_policy import POLICY as TP_POLICY, target as edge_tp
    tp_policy=config.get("_tpReferencePolicy",TP_POLICY)
    from .grid_pair_step import POLICY as STEP_POLICY, LEGACY as STEP_LEGACY
    pair_policy = config.get('_pairClosePolicy', STEP_POLICY if config.get('closingStrategy') == 'SOURCE_PAIRS_V1' else STEP_LEGACY)
    config = {**config, '_pairClosePolicy': pair_policy, '_initialClosePolicy': config.get('_initialClosePolicy', 'INITIAL_ENTRY_LADDER_V1')}
    config={**config,"_tpReferencePolicy":tp_policy,'_takeProfitReference':config.get('_takeProfitReference','LAST_BUY'),
            '_tpCellIncluded':config.get('_tpCellIncluded',True)}
    from .trading_budget import POLICY,side_budgets,paired_quantity
    policy=config.get('_budgetAllocation',POLICY)
    from .grid_budget_geometry import AUTO_LAYOUT, response_layout
    auto_policy=config.get('_autoTpLayoutPolicy',AUTO_LAYOUT if policy==POLICY else 'LEGACY')
    config={**config,'_budgetAllocation':policy,'_autoTpLayoutPolicy':auto_policy}
    budget = _decimal(config['budget'], 'budget')
    leverage = _decimal(config['leverage'], 'leverage')
    step = _decimal(config['stepPct'], 'step')
    buy_count, sell_count = config['buyCells'] - int(config['_tpCellIncluded']), config['sellCells']
    lot, limits = instrument['lotSizeFilter'], instrument['leverageFilter']
    tick = _decimal(instrument['priceFilter']['tickSize'], 'price tick')
    qty_step = _decimal(lot['qtyStep'], 'quantity step')
    leverage_step = _decimal(limits['leverageStep'], 'leverage step')
    if min(tick, qty_step, leverage_step) <= 0:
        raise ValueError('The exchange has not confirmed the price tick, quantity step or leverage.')
    if (instrument.get('symbol') != config['symbol'] or instrument.get('settleCoin') != 'USDT'
            or instrument.get('status') != 'Trading'
            or not _decimal(limits['minLeverage'], 'leverage') <= leverage <= _decimal(limits['maxLeverage'], 'leverage')
            or leverage % leverage_step):
        raise ValueError('The exchange has not confirmed the instrument or the selected leverage.')
    maker = _decimal(fee['makerFeeRate'], 'maker fee')
    taker = _decimal(fee['takerFeeRate'], 'taker fee')
    if not (0 <= maker < 1 and 0 <= taker < 1):
        raise ValueError('The exchange has not confirmed the allowable fee.')
    delayed = config.get('entryPrice')
    if fill_price is None:
        bid = _decimal(ticker.get('bid1Price'), 'best BUY price')
        ask = _decimal(ticker.get('ask1Price'), 'best SELL price')
        if not 0 < bid < ask:
            raise ValueError('The exchange did not confirm the order book.')
        entry = _decimal(delayed, 'entry price') if delayed is not None else bid
        if delayed is not None and (entry <= bid or entry % tick):
            raise ValueError('The price of a deferred SELL must be higher than the best BUY and correspond to the price step.')
    else:
        entry = fill_price
    if entry <= 0:
        raise ValueError('The exchange has not confirmed the entry price.')

    spacing = entry * step / 100
    prices = [(_snap_down if offset <= 0 else _snap_up)(entry + offset * spacing, tick)
              for offset in range(-buy_count, sell_count + 1)]
    if min(prices) <= 0 or len(set(prices)) != len(prices):
        raise ValueError('SHORT levels must be positive and different after rounding.')
    take_profit = _decimal(config['takeProfitPct'], 'Take Profit') if config.get('takeProfitPct') is not None else None
    automatic_tp = (protection_take_profit if protection_take_profit is not None else automatic_take_profit(prices, tick)) if take_profit is None else None
    stop_loss = _decimal(config['stopLossPct'], 'Stop Loss') if config.get('stopLossPct') is not None else None
    reference = protection_entry if protection_entry is not None else entry
    tp_reference=(protection_tp_reference if protection_tp_reference is not None else prices[0]) if config['_takeProfitReference']=='LAST_BUY' else None
    if tp_policy != TP_POLICY:
        validate_short_exits(reference, tick, prices, take_profit, stop_loss, automatic_tp=automatic_tp,tp_reference=tp_reference)
    tp, _ = short_exit_prices(reference, tick, take_profit, stop_loss, automatic_tp=automatic_tp,tp_reference=tp_reference)

    # The entry funds each initial reduce-only BUY plus one retained lot.
    # Any upper interval can independently add one more opening lot.
    upper_total = sum(prices[buy_count + 1:])
    opening_notional = entry * (buy_count + 1) + upper_total
    rate = max(maker, taker)
    capital_rate = 1 / leverage + 2 * rate
    if held_quantity is not None:
        raw_qty = min(held_quantity / (buy_count + 1), (budget / capital_rate - held_quantity * entry) / upper_total)
        qty = _snap_down(raw_qty, qty_step)
        total_capital = (held_quantity * entry + qty * upper_total) * capital_rate
        required_cash = qty * upper_total * capital_rate
    else:
        if policy==POLICY:
            entry_unit=entry*(buy_count+1)*capital_rate
            opening_unit=upper_total*capital_rate
            # An exact native fill is an existing position, not a new sizing
            # request. Preserve its approved lot when a fill/tick moves a
            # planned half slightly; fresh opening admission remains mandatory.
            qty=fixed_qty if confirmed_fill else paired_quantity(budget-_decimal(config.get('_reserveFirst',{}).get('liquidationReserveUsdt','0'),'reserve'),entry_unit,opening_unit,qty_step,fixed=fixed_qty)
        else:
            qty = fixed_qty if fixed_qty is not None else _snap_down(budget / (opening_notional * capital_rate), qty_step)
        total_capital = qty * opening_notional * capital_rate
        required_cash = budget
    if (not confirmed_fill and total_capital > budget) or available is None or available < required_cash:
        raise ValueError('There are not enough confirmed free USDT for the SHORT budget.')
    initial_qty = held_quantity if held_quantity is not None else qty * (buy_count + 1)
    max_position = initial_qty + qty * sell_count
    max_limit = min(_decimal(lot['maxOrderQty'], 'order limit'),
                    _decimal(lot.get('postOnlyMaxOrderQty') or lot['maxOrderQty'], 'PostOnly limit'))
    max_market = _decimal(lot.get('maxMktOrderQty'), 'market order limit')
    if (qty <= 0 or qty % qty_step or not _decimal(lot['minOrderQty'], 'minimum quantity') <= qty <= max_limit
            or qty * prices[0] < _decimal(lot['minNotionalValue'], 'minimum notional')
            or max_position > max_market
            or (delayed is not None and initial_qty > max_limit)):
        raise ValueError('Cells, entry or complete closure of SHORT do not pass exchange restrictions.')
    max_notional = max_position * prices[-1]
    blockers = instrument_blockers(instrument, leverage=leverage, notional=max_notional, quantity=qty, market=True)
    blockers += instrument_blockers(instrument, leverage=leverage, notional=max_notional,
                                   quantity=initial_qty, market=delayed is None)
    if blockers:
        raise ValueError(blockers[0])

    worst = min(qty * (high - low - (high + low) * rate) for low, high in zip(prices, prices[1:]))
    minimum = _decimal(config.get('minNetProfitUsdt') or '0', 'minimum NET')
    if worst <= 0 or worst < minimum:
        from .grid_net_diagnostic import NetProfitError, detail
        low, high = min(zip(prices, prices[1:]), key=lambda pair: qty * (pair[1]-pair[0]-(pair[1]+pair[0])*rate))
        raise NetProfitError(detail(quantity=qty, low=low, high=high, center=entry, tick=tick,
            minimum=minimum, low_fee=rate, high_fee=rate, step=step, config=config, direction='SHORT'))
    # Initial inventory has its own confirmed closing route. Further opening
    # SELLs may wait at zero admission until a closing rung becomes free.
    opening_admission=None
    if held_quantity is None:
        check_plan = dict(prices=list(map(_text, prices)), priceTick=_text(tick),entryReference=_text(entry),
                          pairClosePolicy=pair_policy, gridType='SHORT',stepPct=_text(step),takeProfitPrice=_text(tp), config=config,takeProfitReferencePrice=_text(tp_reference or reference),takeProfitReference=config['_takeProfitReference'])
        initial_buys = [dict(price=_text(v)) for v in prices[:buy_count]]
        if auto_policy==AUTO_LAYOUT:
            openings=[dict(target=_text(prices[index]),quantity=_text(qty),response=_text(prices[index-1]))
                      for index in range(buy_count+1,len(prices))]
            responses=response_layout('Sell',entry,initial_qty,[o['price'] for o in initial_buys],openings,
                prices=check_plan['prices'],tick=tick,minimum=minimum,maker=maker,taker=taker,closing_strategy=config.get('closingStrategy','POSITION_AVERAGE'), pair_close_policy=pair_policy, step_pct=step)
            automatic_reference=min([prices[0]]+responses)
            if tp_policy == TP_POLICY:
                tp_reference=prices[0]
                tp=edge_tp(tp_reference,tick,-1,take_profit)
                automatic_tp=tp if take_profit is None else None
                check_plan.update(takeProfitPrice=_text(tp),takeProfitReferencePrice=_text(tp_reference))
            elif take_profit is None:
                automatic_tp=automatic_take_profit([_text(automatic_reference)],tick)
                tp=automatic_tp;check_plan['takeProfitPrice']=_text(tp)
            # Both sides are required: do not turn a failed opening proof into
            # an informational warning after committing the initial position.
            validate_opening_closes(check_plan,entry,initial_qty,initial_buys,openings[:1],maker,taker)
        try:
            validate_opening_closes(check_plan, entry, initial_qty, initial_buys,
                [dict(target=_text(prices[buy_count + 1]), quantity=_text(qty),
                      response=_text(prices[buy_count]))], maker, taker)
        except ClosingPlacementError:
            if auto_policy==AUTO_LAYOUT:raise
            opening_admission=dict(status='WAITING_CLOSING_ROOM',
                message='The initial position and closing BUY orders are ready. Additional SELL orders will wait for a free step after closing purchases. Take Profit and minimum profit are preserved.')
    if tp_policy == TP_POLICY and (held_quantity is not None or auto_policy != AUTO_LAYOUT):
        tp_reference=protection_tp_reference if protection_tp_reference is not None else prices[0]
        tp=protection_take_profit if protection_take_profit is not None else edge_tp(tp_reference,tick,-1,take_profit)
        automatic_tp=tp if take_profit is None else None
    validate_short_exits(reference,tick,prices,take_profit,stop_loss,automatic_tp=automatic_tp,tp_reference=tp_reference)
    _, stop = short_exit_prices(protection_entry if protection_entry is not None else entry, tick, take_profit, stop_loss)
    risk = _planned_stop_risk(dict(stopLossPriceDecimal=stop, pricesDecimal=prices, buyCells=buy_count,
                                  gridCount=len(prices) - 1, qtyPerCellDecimal=qty, initialMarketQtyDecimal=initial_qty,
                                  centerPriceDecimal=entry, makerFeeRateDecimal=maker, takerFeeRateDecimal=taker), direction=-1)
    initial_pair_close = None
    if pair_policy == STEP_POLICY:
        from .grid_pair_step import quoted
        initial_pair_close = quoted(entry, step, tick, qty, maker, taker, minimum, direction=-1)
        if initial_pair_close <= tp:
            raise ValueError('The exact initial pair target must be above the separate TP.')
    return dict(gridType='SHORT', initialClosePolicy=config['_initialClosePolicy'], pairClosePolicy=pair_policy, initialPairClosePrice=_text(initial_pair_close) if initial_pair_close is not None else None, config=config, symbol=config['symbol'], budget=_text(budget),initialOpeningAdmission=opening_admission,
                confirmedFillActivation=confirmed_fill,
                postFillCapitalReview=dict(totalEstimateUsdt=_text(total_capital),openingEstimateUsdt=_text(qty*upper_total*capital_rate),
                    openingOrdersRequireFreshAdmission=True) if confirmed_fill else None,
                budgetAllocation=policy,budgetSplit=(config.get('_reserveFirst') or (side_budgets(budget) if policy==POLICY else None)) if held_quantity is None else None,
                tpReferencePolicy=tp_policy,takeProfitBufferPct="0.5" if tp_policy==TP_POLICY else "0.10",
                autoTpLayoutPolicy=auto_policy,requiresTwoSidedStart=held_quantity is None and auto_policy==AUTO_LAYOUT,
                legacyInventoryPreserved=held_quantity is not None,
                automaticTpLayoutReferencePrice=_text(tp_reference if tp_policy==TP_POLICY else automatic_reference) if held_quantity is None and auto_policy==AUTO_LAYOUT else None,
                initialPositionCapitalUsdt=_text(initial_qty*entry*capital_rate),openingCapitalUsdt=_text(qty*upper_total*capital_rate),
                leverage=_text(leverage), prices=list(map(_text, prices)), centerIndex=buy_count,
                entryReference=_text(protection_entry if protection_entry is not None else entry),
                takeProfitReference=config['_takeProfitReference'],takeProfitReferencePrice=_text(tp_reference or reference),
                takeProfitPrice=_text(tp), automaticTakeProfitPrice=_text(automatic_tp),
                entryQuantity=_text(initial_qty), quantity=_text(qty), priceTick=_text(tick),
                maxPositionQty=_text(max_position), stepPct=_text(step), makerFeeRate=_text(maker),
                takerFeeRate=_text(taker), feeSource=fee['source'], marginMode='ISOLATED_MARGIN',
                worstCellNetUsdt=_text(worst), stopLossEnabled=config.get('stopLossPct') is not None,
                plannedStopRiskUsdt=_text(risk),
                autoMarginEnabled=config.get('autoMarginEnabled', False) is True)


def plan_short(config, instrument, ticker, fee, available, **kwargs):
    from .grid_position_build import apply_short
    return apply_short(_plan_short_full(config, instrument, ticker, fee, available, **kwargs))


def reduce_only(order, plan):
    from .grid_neutral_inventory import closing as inventory_closing
    return inventory_closing(order,plan) or order['kind'] in {'CLOSE', 'TP', 'PARTIAL_CLOSE'} or (
        is_short(plan) and order['kind'] == 'CELL' and order['side'] == 'Buy'
    )


def closing_ceiling(average, quantity, minimum, maker, taker, tick):
    return _snap_down((average * (1 - taker) - minimum / quantity) / (1 + maker), tick)


def updated_stop_risk(plan, take_profit, stop_loss):
    reference = _decimal(plan['entryReference'], 'entry')
    _, stop = short_exit_prices(reference, _decimal(plan['priceTick'], 'price tick'), take_profit, stop_loss)
    return _text(_planned_stop_risk(dict(stopLossPriceDecimal=stop,
        pricesDecimal=[_decimal(p, 'level') for p in plan['prices']], buyCells=plan['centerIndex'],
        gridCount=len(plan['prices']) - 1, qtyPerCellDecimal=_decimal(plan['quantity'], 'cell'),
        initialMarketQtyDecimal=_decimal(plan['entryQuantity'], 'initial quantity'),
        centerPriceDecimal=_decimal(plan.get('retainedAverage', reference), 'center'),
        makerFeeRateDecimal=_decimal(plan['makerFeeRate'], 'maker'), takerFeeRateDecimal=_decimal(plan['takerFeeRate'], 'taker')),
        direction=-1))


def closing_buy_price(plan, average, quantity, base, occupied, maker, taker, *, book=None, source_price=None, source_fee_usdt=None, source_steps=1, source_target=None):
    """One placement rule for preflight, opening admission and actual BUY send."""
    from .grid_adaptive_ladder import free_buy_price, step_size
    tick = _decimal(plan['priceTick'], 'tick')
    from .grid_directional_strategy import paired
    if paired(plan):
        if source_price is None or source_price <= 0:
            raise ValueError('The corresponding pair\'s SELL is unconfirmed.')
        average = source_price
    from .grid_pair_step import enabled as step_enabled, target as step_target, quoted, passive
    if step_enabled(plan):
        if source_target is not None:
            from .grid_pair_step import checked_target
            price = checked_target(source_target, source_price, quantity, source_fee_usdt, maker,
                plan['config'].get('minNetProfitUsdt') or 0, direction=-1)
        else:
            price = (step_target(source_price, plan['stepPct'], tick, quantity, source_fee_usdt, maker,
                            plan['config'].get('minNetProfitUsdt') or 0, direction=-1, steps=source_steps)
                 if source_fee_usdt is not None else
                 quoted(source_price, plan['stepPct'], tick, quantity, maker, taker,
                        plan['config'].get('minNetProfitUsdt') or 0, direction=-1))
        if price <= _decimal(plan['takeProfitPrice'], 'TP'):
            raise ClosingPlacementError('The exact pair target must be above the separate TP.')
        if book is not None:
            passive(price, book, direction=-1)
        return price
    maximum = closing_ceiling(average, quantity,
        _decimal(plan['config'].get('minNetProfitUsdt') or 0, 'minimum NET'), maker, taker, tick)
    if paired(plan) and source_fee_usdt is not None:
        from .grid_pair_fees import closing_bound
        maximum=closing_bound('Buy',source_price,quantity,source_fee_usdt,maker,
            _decimal(plan['config'].get('minNetProfitUsdt') or 0,'minimum NET'),tick)
    if book is not None:
        bid,ask=(_decimal(book[s][0][0], 'order book') for s in ('b','a'))
        if not 0 < bid < ask:raise ValueError('The exchange did not confirm the order book for closing.')
        maximum=min(maximum,_snap_up(ask,tick)-tick)
    price = free_buy_price(min(base, maximum),
        step_size([{'price':v} for v in plan['prices']]), occupied, tick)
    if price <= 0 or price <= _decimal(plan['takeProfitPrice'], 'TP'):
        raise ClosingPlacementError(closing_room_message(plan,price,maximum,tick))
    return price


def closing_room_message(plan, price, maximum, tick):
    """Explain the actual rejected rung, with an exact non-applied TP bound."""
    from decimal import Decimal,ROUND_CEILING
    from .grid_adaptive_ladder import step_size
    show=lambda value:_text(value).replace('.',',')
    tp=_decimal(plan['takeProfitPrice'],'TP')
    step=step_size([{'price':v} for v in plan['prices']])
    minimum=_decimal(plan['config'].get('minNetProfitUsdt') or 0,'minimum NET')
    lines=['There is no room for another closing purchase.',
        f'At step {show(step)} USDT, the next free BUY is {show(price)} USDT, and Take Profit is {show(tp)} USDT. BUY must be higher than Take Profit.']
    limit=price-tick
    if limit>0:
        lines.append(f'For this calculation, while maintaining the step and minimum {show(minimum)} USDT, Take Profit should not be higher than {show(limit)} USDT.')
        if plan.get('entryReference'):
            entry=take_profit_reference(plan) or _decimal(plan['entryReference'],'entry')
            pct=((1-limit/entry)*100).quantize(Decimal('.000001'),rounding=ROUND_CEILING)
            if 0<pct<100:
                lines.append(f'In the “Take Profit, %” field, this means at least {show(pct)}%. This is an order placement threshold, not a return recommendation.')
        lines.append('Parameters were not changed. Edit TP or other grid parameters and calculate again.')
    else:
        lines.append('The current range does not fit another step with a positive price. Change the step or number of cells and repeat the calculation.')
    return '\n'.join(lines)


def closing_buy_layout(run, position, orders, book, tick, maker, taker):
    """One passive, profitable complete layout for existing and waiting closes."""
    from .grid_shift import plan as ladder_plan
    from .grid_ladder_layout import rung_ranks, saved_layout
    from .grid_adaptive_ladder import step_size
    selected=[o for o in orders if o['kind']=='CELL' and o['side']=='Buy'
              and o['status'] not in {'FILLED','CANCELLED','REJECTED'}]
    if any(o['status'] not in {'OPEN','WAITING'} or o.get('pending_price') is not None
           or _decimal(o.get('executed_quantity') or 0,'fill') != 0 for o in selected):
        raise ValueError('Confirming closing-cell fills.')
    tick=_decimal(tick,'tick');average=_decimal(position['avgPrice'],'average')
    bid,ask=(_decimal(book[s][0][0],'order book') for s in ('b','a'))
    if not 0 < bid < ask:raise ValueError('The exchange did not confirm the order book for closing.')
    step=step_size([{'price':v} for v in run['plan']['prices']])
    ranks=rung_ranks(selected,saved_layout(run.get('grid_shift_state'),'Buy'),physical=True)
    minimum=_decimal(run['plan']['config'].get('minNetProfitUsdt') or 0,'minimum NET')
    cap=_snap_up(ask,tick)-tick
    for o in selected:
        rank,_=ranks[str(o['id'])]
        cap=min(cap,closing_ceiling(average,_decimal(o['quantity'],'volume'),minimum,maker,taker,tick)+step*(rank-1))
    return ladder_plan(dict(take_profit_price=run['plan']['takeProfitPrice'],grid_shift_state=run.get('grid_shift_state'),
        _shift_side='Buy',_physical_rungs=True,_closing_price_cap=cap),position,
        [dict(o,status='NEW',exchange_order_id=o['exchange_order_id'] or f"waiting:{o['id']}") for o in selected],
        [{'price':v} for v in run['plan']['prices']],book,tick,entry_side='Sell')


def validate_opening_closes(plan, average, size, closing, openings, maker, taker):
    """Deterministic limit-fill scenario; no credit for future BUYs or shifts.

    Existing native/journaled closing prices remain occupied. Each opening must
    leave a valid successor before another opening is admitted.
    """
    occupied = [_decimal(v, 'BUY') for o in closing
                for v in (o['price'], o.get('pending_price')) if v is not None]
    from .grid_adaptive_ladder import step_size
    step = step_size([{'price':v} for v in plan['prices']])
    for opening in openings:
        quantity = _decimal(opening['quantity'], 'volume')
        target = _decimal(opening['target'], 'SELL')
        from .grid_position_build import gradual
        if quantity <= 0 or size < 0 or (size == 0 and not gradual(plan)) or target <= 0:
            raise ValueError('The volume or price for calculating the closing BUY has not been confirmed.')
        average = (average * size + target * quantity) / (size + quantity)
        size += quantity
        base = _decimal(opening.get('response') or target-step, 'BUY')
        occupied.append(closing_buy_price(plan, average, quantity, base, occupied, maker, taker, source_price=target))
