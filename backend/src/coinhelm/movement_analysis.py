"""Descriptive hourly movement metrics; no trading score or admission rules."""
from decimal import Decimal, InvalidOperation

HOUR_MS = 3600000


def quantile(values, probability):
    """Linear interpolation on sorted observations, position=(n-1)*p."""
    if not values:
        return None
    values = sorted(values)
    position = Decimal(len(values)-1) * probability
    lower = int(position)
    upper = min(lower+1, len(values)-1)
    return values[lower] + (values[upper]-values[lower]) * (position-lower)


def rolling_metrics(rows, trend_threshold):
    result = {}
    for hours in (6, 24):
        efficiencies = []
        excluded_flat = excluded_gap = 0
        for start in range(max(0, len(rows)-hours)):
            window = rows[start:start+hours+1]
            if any(window[i][0]-window[i-1][0] != HOUR_MS for i in range(1,len(window))):
                excluded_gap += 1
                continue
            closes = [row[1] for row in window]
            path = sum((abs(closes[i]-closes[i-1]) for i in range(1,len(closes))), Decimal(0))
            if not path:
                excluded_flat += 1
                continue
            efficiencies.append(abs(closes[-1]-closes[0])/path)
        chops = [1-value for value in efficiencies]
        def stored(value): return str(value) if value is not None else None
        result[f"choppiness{hours}h"] = dict(
            median=stored(quantile(chops,Decimal("0.5"))),
            p25=stored(quantile(chops,Decimal("0.25"))),
            p75=stored(quantile(chops,Decimal("0.75"))),
            validWindows=len(chops), excludedFlatWindows=excluded_flat,
            excludedGapWindows=excluded_gap, totalWindows=max(0,len(rows)-hours))
        if hours == 24:
            trend_count = sum(value >= trend_threshold for value in efficiencies)
            result["trendWindowRate24h"] = str(Decimal(trend_count)/len(efficiencies)) if efficiencies else None
            result["trendWindows24h"] = trend_count
    return result


def movement_metrics(candles, *, significant_move_threshold, look_ahead_hours,
                     trend_efficiency_threshold=Decimal("0.40")):
    unknown = dict(directionChangeRate=None, efficiencyRatio=None, choppinessRatio=None,
                   significantMovesCount=None, evaluatedMovesCount=None, reversedMovesCount=None,
                   reversalRate=None, directionTransitions=None, directionChanges=None,
                   unobservedMovesCount=None, rolling=rolling_metrics([],trend_efficiency_threshold),
                   recovery=dict(median=None, rate25=None, rate50=None, rate75=None, eventCount=0), status="incompleteHourlySeries")
    try:
        rows = []
        for candle in candles:
            timestamp, close = Decimal(str(candle[0])), Decimal(str(candle[4]))
            if not timestamp.is_finite() or timestamp != timestamp.to_integral_value() or not close.is_finite() or close <= 0:
                return unknown
            rows.append((int(timestamp), close))
        rows.sort()
    except (InvalidOperation, ValueError, TypeError, IndexError):
        return unknown
    rolling = rolling_metrics(rows, trend_efficiency_threshold)
    unknown["rolling"] = rolling
    if len(rows) < 2 or any(rows[i][0] - rows[i-1][0] != HOUR_MS for i in range(1,len(rows))):
        return unknown
    closes = [row[1] for row in rows]
    changes = [closes[i]-closes[i-1] for i in range(1,len(closes))]
    signs = [1 if change > 0 else -1 for change in changes if change]
    transitions = max(0,len(signs)-1)
    direction_changes = sum(signs[i] != signs[i-1] for i in range(1,len(signs)))
    path = sum(map(abs, changes), Decimal(0))
    efficiency = abs(closes[-1]-closes[0])/path if path else None
    significant = evaluated = reversed_count = 0
    recoveries = []
    for i in range(1,len(closes)):
        move = closes[i]/closes[i-1]-1
        if abs(move)*100 < significant_move_threshold:
            continue
        significant += 1
        if i + look_ahead_hours >= len(closes):
            continue
        evaluated += 1
        future = closes[i+1:i+look_ahead_hours+1]
        opposite = max(Decimal(0), closes[i]-min(future) if move > 0 else max(future)-closes[i])
        recovery = opposite / abs(closes[i]-closes[i-1])
        recoveries.append(recovery)
        reversed_count += opposite > 0
    return dict(
        directionChangeRate=str(Decimal(direction_changes)/transitions) if transitions else None,
        directionTransitions=transitions, directionChanges=direction_changes,
        efficiencyRatio=str(efficiency) if efficiency is not None else None,
        choppinessRatio=str(1-efficiency) if efficiency is not None else None,
        significantMovesCount=significant, evaluatedMovesCount=evaluated,
        unobservedMovesCount=significant-evaluated, reversedMovesCount=reversed_count,
        reversalRate=str(Decimal(reversed_count)/evaluated) if evaluated else None, status="ok",
        firstCandleAt=rows[0][0], lastCandleAt=rows[-1][0], rolling=rolling,
        recovery=dict(median=str(quantile(recoveries,Decimal("0.5"))) if recoveries else None,
            rate25=str(Decimal(sum(r >= Decimal("0.25") for r in recoveries))/len(recoveries)) if recoveries else None,
            rate50=str(Decimal(sum(r >= Decimal("0.50") for r in recoveries))/len(recoveries)) if recoveries else None,
            rate75=str(Decimal(sum(r >= Decimal("0.75") for r in recoveries))/len(recoveries)) if recoveries else None,
            eventCount=len(recoveries)),
    )
