"""Market opportunities on sampled prices, without positions, fills or PnL."""
from bisect import bisect_left, bisect_right
from decimal import Decimal, localcontext, ROUND_FLOOR, ROUND_CEILING

OFFSETS = tuple(Decimal(x) for x in ("0", "0.2", "0.4", "0.6", "0.8"))
DEFAULT_STEPS = ("0.20", "0.30", "0.50", "0.75", "1.00")
DISCLAIMER = "The calculation uses a sequence of 1m Close prices and does not reconstruct intraminute movement or actual fills."


def simulate(prices, levels):
    """Boundary ownership: (previous,current] up, [current,previous) down.

    FREE is absence from states. DOWN_ENTRY_OPEN closes at the upper boundary;
    UP_ENTRY_OPEN closes at the lower. A crossing changes its cell exactly once.
    Each eligible entry is either completed or still open; no cancellations.
    """
    states = {}
    up = down = entries = completed = 0
    for previous, current in zip(prices, prices[1:]):
        if current > previous:
            crossed = range(bisect_right(levels, previous), bisect_right(levels,current))
            for index in crossed:
                up += 1
                cell = index-1
                if cell < 0: raise ValueError("Grid boundaries do not cover price path")
                state = states.get(cell, "FREE")
                if state == "DOWN_ENTRY_OPEN":
                    completed += 1
                    del states[cell]
                elif state == "FREE":
                    entries += 1
                    states[cell] = "UP_ENTRY_OPEN"
                assert entries == completed + len(states)
        elif current < previous:
            crossed = range(bisect_left(levels,previous)-1, bisect_left(levels,current)-1,-1)
            for index in crossed:
                down += 1
                cell = index
                if cell >= len(levels)-1: raise ValueError("Grid boundaries do not cover price path")
                state = states.get(cell, "FREE")
                if state == "UP_ENTRY_OPEN":
                    completed += 1
                    del states[cell]
                elif state == "FREE":
                    entries += 1
                    states[cell] = "DOWN_ENTRY_OPEN"
                assert entries == completed + len(states)
    return dict(rawCrossings=up+down, upCrossings=up, downCrossings=down,
        eligibleEntries=entries, completedCycles=completed, openOpportunitiesAtEnd=len(states),
        completionRate=str(Decimal(completed)/entries) if entries else None,
        completedPerRawCrossing=str(Decimal(completed)/(up+down)) if up+down else None)


def levels_for(prices, step_percent, offset):
    with localcontext() as context:
        context.prec = 40
        anchor=prices[0]
        q=1+step_percent/100
        logq=q.ln()
        first=int(((min(prices)/anchor).ln()/logq-offset).to_integral_value(rounding=ROUND_FLOOR))-2
        last=int(((max(prices)/anchor).ln()/logq-offset).to_integral_value(rounding=ROUND_CEILING))+2
        if last-first>20000: raise ValueError("Too many levels: increase the step for this price range.")
        return [anchor * q**(Decimal(k)+offset) for k in range(first,last+1)]


def analyze(prices, steps=DEFAULT_STEPS, *, duration_days=Decimal(30)):
    prices=[Decimal(str(price)) for price in prices]
    if len(prices)<2 or any(not p.is_finite() or p<=0 for p in prices):
        raise ValueError("Price path needs finite positive observations")
    if duration_days<=0: raise ValueError("Analysis duration must be positive")
    output=[]
    for rawstep in steps:
        step=Decimal(str(rawstep))
        if not step.is_finite() or step<=0: raise ValueError("Grid step must be positive")
        per_offset=[]
        for offset in OFFSETS:
            result=simulate(prices,levels_for(prices,step,offset))
            frequency=Decimal(result["completedCycles"])/duration_days
            result.update(offset=str(offset), cyclesPerDay=str(frequency),
                          normalizedCycles7d=str(frequency*7),normalizedCycles30d=str(frequency*30))
            per_offset.append(result)
        aggregates={}
        for metric in ("rawCrossings","upCrossings","downCrossings","eligibleEntries",
                       "completedCycles","openOpportunitiesAtEnd","cyclesPerDay",
                       "normalizedCycles7d","normalizedCycles30d"):
            values=[Decimal(str(row[metric])) for row in per_offset]
            aggregates[metric]=dict(average=str(sum(values)/len(values)),min=str(min(values)),max=str(max(values)))
        entries=sum(r["eligibleEntries"] for r in per_offset)
        cycles=sum(r["completedCycles"] for r in per_offset)
        raw=sum(r["rawCrossings"] for r in per_offset)
        average=Decimal(aggregates["completedCycles"]["average"])
        spread=Decimal(aggregates["completedCycles"]["max"])-Decimal(aggregates["completedCycles"]["min"])
        output.append(dict(stepPercent=str(step),offsets=per_offset,aggregates=aggregates,
            completionRate=str(Decimal(cycles)/entries) if entries else None,
            completedPerRawCrossing=str(Decimal(cycles)/raw) if raw else None,
            offsetSensitivity=str(spread/average) if average else None))
    return output
