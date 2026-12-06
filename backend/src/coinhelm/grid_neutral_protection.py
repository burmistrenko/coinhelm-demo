"""Position-relative exit rules for the shared Neutral run monitor."""
from decimal import Decimal, InvalidOperation, localcontext, ROUND_FLOOR

from psycopg.errors import LockNotAvailable
from psycopg.types.json import Jsonb
from .grid_short import automatic_take_profit, is_short, short_exit_prices, updated_stop_risk, validate_short_exits, take_profit_reference


def observe(run, position, signed_qty, mark, *, short_entry=None):
    tp, sl = run['take_profit_pct'], run['stop_loss_pct']
    automatic_tp = run['plan'].get('automaticTakeProfitPrice') if is_short(run['plan']) and tp is None else None
    from .grid_tp_policy import POLICY as TP_POLICY, target as edge_tp
    edge_policy=run['plan'].get('tpReferencePolicy')==TP_POLICY
    if tp is None and sl is None and automatic_tp is None and not edge_policy and not (run.get('cycle_native_tp_enabled') and run['plan'].get('manualPositionTakeProfitPrice') is not None):
        return None
    revision = run['protection_revision']
    if signed_qty == 0:
        return {'revision': revision, 'status': 'FLAT'}

    try:
        entry = Decimal(str(short_entry if short_entry is not None else position.get('avgPrice')))
        if not entry.is_finite() or entry <= 0 or mark <= 0:
            return {'revision': revision, 'status': 'UNCONFIRMED'}
    except InvalidOperation:
        return {'revision': revision, 'status': 'UNCONFIRMED'}

    is_long = signed_qty > 0
    direction = 1 if is_long else -1
    with localcontext() as context:
        context.prec = 50
        if short_entry is not None:
            tick = Decimal(run['plan']['priceTick'])
            tp_reference=take_profit_reference(run['plan'])
            if run['status'] == 'STARTING' and (automatic_tp is not None or tp_reference is not None):
                plan = run['plan']
                lower = entry * (1 - Decimal(plan['centerIndex']) * Decimal(plan['stepPct']) / 100)
                lower = (lower / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
                if automatic_tp is not None:
                    if plan.get('autoTpLayoutPolicy')=='ALL_OPENING_RESPONSES_V1' and plan.get('automaticTpLayoutReferencePrice'):
                        lower=entry/Decimal(plan['entryReference'])*Decimal(plan['automaticTpLayoutReferencePrice'])
                    automatic_tp = automatic_take_profit([lower], tick, plan.get('takeProfitBufferPct','0.10'))
                if tp_reference is not None:
                    tp_reference=(entry/Decimal(plan["entryReference"])*Decimal(plan["takeProfitReferencePrice"]) if edge_policy else lower)
            tp_price, sl_price = short_exit_prices(entry, tick, tp, sl,
                automatic_tp=Decimal(automatic_tp) if automatic_tp is not None else None,tp_reference=tp_reference)
        else:
            tp_price = edge_tp(run["plan"]["prices"][-1 if is_long else 0],run["plan"]["priceTick"],direction,tp) if edge_policy else entry * (1 + direction * tp / 100) if tp is not None else None
            sl_price = entry * (1 - direction * sl / 100) if sl is not None else None
    if run.get('cycle_native_tp_enabled') and run['plan'].get('manualPositionTakeProfitPrice') is not None:
        tp_price = Decimal(str(run['plan']['manualPositionTakeProfitPrice']))
    if tp_price is not None and run.get('retained_tp_mode','SOFTWARE') == 'SOFTWARE' and not run.get('cycle_native_tp_enabled',False) and (mark >= tp_price if is_long else mark <= tp_price):
        reason = 'TAKE_PROFIT'
    elif sl_price is not None and (mark <= sl_price if is_long else mark >= sl_price):
        reason = 'STOP_LOSS'
    else:
        reason = None
    return {'revision': revision, 'status': 'ARMED', 'reason': reason,
            'side': 'LONG' if is_long else 'SHORT', 'entryPrice': str(entry),
            'takeProfitPrice': str(tp_price) if tp_price is not None else None,
            'stopLossPrice': str(sl_price) if sl_price is not None else None}


def position_tp_price(run, policy):
    """Explicit native TP edit anchored to the reviewed remaining-position average."""
    pct = policy.position_take_profit_pct
    if pct is None:
        return None
    if not run.get('cycle_native_tp_enabled') or run.get('retained_tp_mode', 'SOFTWARE') != 'SOFTWARE':
        raise ValueError('This TP is changed through a separate exchange protection block.')
    snapshot = run.get('snapshot') or {}
    native = snapshot.get('nativeTakeProfit') or {}
    if snapshot.get('ordersReconciled') is not True or native.get('status') != 'OPEN':
        raise ValueError('The current exchange TP is not confirmed. Update the form.')
    average = Decimal(str((snapshot.get('position') or {}).get('avgPrice') or '0'))
    signed = Decimal(str(snapshot.get('signedQuantity') or '0'))
    if (not average.is_finite() or average <= 0 or not signed.is_finite() or signed == 0
            or policy.expected_average_price != average or policy.expected_signed_quantity != signed):
        raise ValueError('The position has changed. Reopen the form before changing the TP.')
    tick = Decimal(str(run['plan'].get('priceTick') or '0'))
    if not tick.is_finite() or tick <= 0 or not Decimal(0) < pct < Decimal(100):
        raise ValueError('The price step or TP percentage is not confirmed.')
    from decimal import ROUND_CEILING
    with localcontext() as context:
        context.prec = 50
        from .grid_tp_policy import POLICY as TP_POLICY, target as edge_tp
        if run["plan"].get("tpReferencePolicy")==TP_POLICY:
            edge=run["plan"]["takeProfitReferencePrice"] if is_short(run["plan"]) else run["plan"]["prices"][-1 if signed>0 else 0]
            return edge_tp(edge,tick,1 if signed>0 else -1,pct)
        raw = average * (1 + (1 if signed > 0 else -1) * pct / 100)
        return (raw / tick).to_integral_value(rounding=ROUND_CEILING if signed > 0 else ROUND_FLOOR) * tick


def set_policy(database, account, policy, journal):
    try:
        with database.connect() as db:
            db.execute("SET LOCAL lock_timeout='5s'")
            db.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(policy.run_id),))
            run = db.execute('''SELECT n.plan,n.snapshot,n.retained_tp_mode,n.take_profit_pct,n.cycle_native_tp_enabled,s.settings FROM neutral_grid_runs n
                LEFT JOIN short_grid_sessions s ON s.id=n.short_session_id
                WHERE n.id=%s AND n.user_id=%s AND n.exchange_connection_id=%s AND n.status IN ('RUNNING','POSITION_ONLY')''',
                (policy.run_id, account['user_id'], account['id'])).fetchone()
            explicit_price = position_tp_price(run, policy) if run else None
            from .grid_tp_policy import POLICY as TP_POLICY
            if run and run["plan"].get("tpReferencePolicy")==TP_POLICY and policy.position_take_profit_pct is not None:
                policy=policy.model_copy(update={"take_profit_pct":policy.position_take_profit_pct})
                explicit_price=None
            if run and run.get('retained_tp_mode','SOFTWARE')!='SOFTWARE' and policy.take_profit_pct!=run['take_profit_pct']:
                raise ValueError('TP is controlled by the exchange order. Change its price in the “Exchange TP” block.')
            if run and is_short(run['plan']):
                plan = run['plan']
                if policy.stop_loss_pct is None and (run['settings'] or {}).get('sessionProfitProtectionEnabled'):
                    raise ValueError('Protecting the profit of a SHORT session requires a valid Stop Loss.')
                validate_short_exits(Decimal(plan['entryReference']), Decimal(plan['priceTick']), plan['prices'],
                                     None if explicit_price is not None else policy.take_profit_pct, policy.stop_loss_pct,
                                     automatic_tp=explicit_price if explicit_price is not None else automatic_take_profit([plan['automaticTpLayoutReferencePrice']] if plan.get('autoTpLayoutPolicy')=='ALL_OPENING_RESPONSES_V1' and plan.get('automaticTpLayoutReferencePrice') else plan['prices'], Decimal(plan['priceTick']),plan.get('takeProfitBufferPct','0.10'))
                                     if explicit_price is not None or policy.take_profit_pct is None else None,
                                     native_residual=run.get('cycle_native_tp_enabled',False),tp_reference=take_profit_reference(plan),
                                     native_tp_reference=policy.expected_average_price if explicit_price is not None else None)
            row = db.execute("""
                UPDATE neutral_grid_runs
                SET take_profit_pct=%s, stop_loss_pct=%s, protection_revision=protection_revision+1
                WHERE id=%s AND user_id=%s AND exchange_connection_id=%s
                  AND status IN ('RUNNING','POSITION_ONLY') AND protection_revision=%s
                RETURNING protection_revision
            """, (policy.take_profit_pct, policy.stop_loss_pct, policy.run_id, account['user_id'],
                  account['id'], policy.revision)).fetchone()
            if not row:
                raise ValueError('The grid state has changed. Update the card before saving TP/SL.')
            if run:
                previous_plan = run['plan']
                plan = dict(previous_plan)
                if explicit_price is not None:
                    plan['manualPositionTakeProfitPrice'] = str(explicit_price)
                    plan['manualPositionTakeProfitBasis'] = str(policy.expected_average_price)
                elif policy.take_profit_pct != run['take_profit_pct']:
                    plan.pop('manualPositionTakeProfitPrice', None)
                    plan.pop('manualPositionTakeProfitBasis', None)
                run = {**run, 'plan': plan}
                if not is_short(plan) and (explicit_price is not None or plan != previous_plan):
                    if explicit_price is not None:
                        plan['takeProfitPrice'] = str(explicit_price)
                    db.execute('UPDATE neutral_grid_runs SET plan=%s WHERE id=%s', (Jsonb(plan), policy.run_id))
            if run and is_short(run['plan']):
                risk = updated_stop_risk(run['plan'], policy.take_profit_pct, policy.stop_loss_pct)
                plan = {**run['plan'], 'plannedStopRiskUsdt': risk}
                automatic_tp = automatic_take_profit([plan['automaticTpLayoutReferencePrice']] if plan.get('autoTpLayoutPolicy')=='ALL_OPENING_RESPONSES_V1' and plan.get('automaticTpLayoutReferencePrice') else plan['prices'], Decimal(plan['priceTick']),plan.get('takeProfitBufferPct','0.10')) if policy.take_profit_pct is None else None
                tp_price, _ = short_exit_prices(Decimal(plan['entryReference']), Decimal(plan['priceTick']),
                    policy.take_profit_pct, policy.stop_loss_pct, automatic_tp=automatic_tp,tp_reference=take_profit_reference(plan))
                tp_price = Decimal(plan['manualPositionTakeProfitPrice']) if plan.get('manualPositionTakeProfitPrice') is not None else tp_price
                plan.update(automaticTakeProfitPrice=str(automatic_tp) if automatic_tp is not None else None,
                            takeProfitPrice=str(tp_price))
                db.execute('UPDATE neutral_grid_runs SET plan=%s WHERE id=%s', (Jsonb(plan), policy.run_id))
            journal(db, policy.run_id, 'EXIT_PROTECTION_SAVED', {
                **policy.model_dump(mode='json', by_alias=True, exclude={'run_id', 'revision'}),
                'revision': row['protection_revision'],
            })
    except LockNotAvailable as exc:
        raise ValueError('The grid performs the operation. Save TP/SL again.') from exc
    return {'protectionRevision': row['protection_revision']}
