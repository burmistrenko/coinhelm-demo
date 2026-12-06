"""Exchange-neutral filtering over raw contract catalog and normalized tickers."""
from decimal import Decimal, InvalidOperation

DAY_MS = 86_400_000


def filter_universe(catalog, tickers, *, now_ms, min_age_days, min_quote_volume):
    tickers_by_symbol = {row.get("symbol"): row for row in tickers}
    eligible, details = [], {}
    stats = dict(catalogTotal=len(catalog), available=0, agePassed=0,
                 liquidityPassed=0, rejected={})

    def reject(reason):
        stats["rejected"][reason] = stats["rejected"].get(reason, 0) + 1

    seen = set()
    for contract in catalog:
        symbol = contract.get("symbol")
        if not symbol or symbol in seen:
            reject("invalidOrDuplicateSymbol")
            continue
        seen.add(symbol)
        if (contract.get("quoteAsset") != "USDT" or
                contract.get("contractType") != "PERPETUAL" or
                contract.get("status") != "TRADING"):
            reject("inactiveOrUnsupportedContract")
            continue
        stats["available"] += 1
        try:
            onboard = Decimal(str(contract.get("onboardDate")))
            if not onboard.is_finite() or onboard != onboard.to_integral_value() or not 0 < onboard <= now_ms:
                raise ValueError
            age_days = (now_ms - int(onboard)) // DAY_MS
        except (InvalidOperation, ValueError, TypeError):
            reject("invalidOnboardDate")
            continue
        if age_days < min_age_days:
            reject("age")
            continue
        stats["agePassed"] += 1
        ticker = tickers_by_symbol.get(symbol)
        if ticker is None:
            reject("missingTicker")
            continue
        try:
            volume = Decimal(str(ticker.get("turnover24h")))
            if not volume.is_finite() or volume < 0:
                raise ValueError
        except (InvalidOperation, ValueError, TypeError):
            reject("invalidQuoteVolume")
            continue
        if volume < min_quote_volume:
            reject("liquidity")
            continue
        stats["liquidityPassed"] += 1
        eligible.append(ticker)
        details[symbol] = dict(onboardDate=int(onboard), ageDays=age_days,
                               quoteVolume24h=str(volume))
    return eligible, details, stats
