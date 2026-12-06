"""Descriptive Phase 1 statistics on complete, aligned hourly trade candles."""
from __future__ import annotations

from dataclasses import dataclass
from math import expm1, fsum, isfinite, log, log1p, sqrt, ulp
from statistics import NormalDist, mean, median


@dataclass(frozen=True)
class Candle:
    open_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    turnover: float


@dataclass(frozen=True)
class MetricSettings:
    btc_epsilon: float = 0.0001
    min_side_samples: int = 30
    min_up_beta: float = 0.05
    stability_windows: int = 3
    max_hourly_price_factor: float = 2.0

    def __post_init__(self):
        if (not isfinite(self.btc_epsilon) or self.btc_epsilon < 0
                or type(self.min_side_samples) is not int or self.min_side_samples < 3
                or not isfinite(self.min_up_beta) or self.min_up_beta <= 0
                or type(self.stability_windows) is not int or self.stability_windows < 2
                or not isfinite(self.max_hourly_price_factor) or self.max_hourly_price_factor <= 1):
            raise ValueError('Invalid market metric settings.')


def _fit(x: list[float], y: list[float], minimum: int) -> dict:
    result = dict(samples=len(x), beta=None, alpha=None, r2=None, confidence95=None, reliability='INSUFFICIENT_SAMPLES')
    if len(x) < minimum:
        return result
    x_mean, y_mean = mean(x), mean(y)
    dx, dy = [a - x_mean for a in x], [b - y_mean for b in y]
    xx = fsum(a * a for a in dx)
    if max(x) - min(x) <= ulp(1.0):
        return {**result, 'reliability': 'NO_PREDICTOR_VARIATION'}
    yy = fsum(b * b for b in dy)
    beta = fsum(a * b for a, b in zip(dx, dy)) / xx
    residual = fsum((b - beta * a) ** 2 for a, b in zip(dx, dy))
    stderr = sqrt(residual / (len(x) - 2) / xx)
    radius = NormalDist().inv_cdf(0.975) * stderr
    interval = [beta - radius, beta + radius]
    return dict(samples=len(x), beta=beta, alpha=y_mean - beta * x_mean,
                r2=max(0.0, 1 - residual / yy) if yy else None, confidence95=interval, standardError=stderr,
                reliability='CROSSES_ZERO' if interval[0] <= 0 <= interval[1] else 'NONZERO_IN_SAMPLE')


def _conditional(btc: list[float], alt: list[float], settings: MetricSettings) -> dict:
    up, down = [], []
    for x, y in zip(btc, alt):
        if x > settings.btc_epsilon:
            up.append((x, y))
        elif x < -settings.btc_epsilon:
            down.append((x, y))

    def side(pairs):
        return _fit([x for x, _ in pairs], [y for _, y in pairs], settings.min_side_samples)

    upper, lower = side(up), side(down)
    result = dict(up=upper, down=lower, excludedSamples=len(btc) - len(up) - len(down),
                  asymmetryRatio=None, asymmetryApproxConfidence95=None)
    u, d = upper['beta'], lower['beta']
    if u is None or d is None:
        return {**result, 'asymmetryStatus': 'UNAVAILABLE_SIDE_ESTIMATE'}
    if u <= 0 or d <= 0:
        return {**result, 'asymmetryStatus': 'NONPOSITIVE_BETA'}
    if u < settings.min_up_beta:
        return {**result, 'asymmetryStatus': 'NEAR_ZERO_UP_BETA'}
    # Bonferroni rectangle for the two approximate intervals. No assumption
    # that the two estimates are independent is needed for the union bound.
    z = NormalDist().inv_cdf(0.9875)
    u_radius, d_radius = z * upper['standardError'], z * lower['standardError']
    if u - u_radius < settings.min_up_beta or d - d_radius <= 0:
        return {**result, 'asymmetryStatus': 'UNCERTAIN_BETA'}
    return {**result, 'asymmetryStatus': 'ESTIMATED', 'asymmetryRatio': d / u,
            'asymmetryApproxConfidence95': [(d - d_radius) / (u + u_radius), (d + d_radius) / (u - u_radius)]}


def _drawdown(candles: list[Candle]) -> dict:
    peak = worst_peak = trough = 0
    maximum = 0.0
    for i, candle in enumerate(candles):
        if candle.close >= candles[peak].close:
            peak = i
        depth = 1 - candle.close / candles[peak].close
        if depth > maximum:
            maximum, worst_peak, trough = depth, peak, i
    recovery = next((i for i in range(trough + 1, len(candles))
                     if candles[i].close >= candles[worst_peak].close), None) if maximum else None
    return dict(maxDrawdownPct=maximum * 100, currentDrawdownPct=(1 - candles[-1].close / candles[peak].close) * 100,
                peakOpenMs=candles[worst_peak].open_ms if maximum else None,
                troughOpenMs=candles[trough].open_ms if maximum else None,
                recoveryOpenMs=candles[recovery].open_ms if recovery is not None else None,
                troughToRecoveryHours=recovery - trough if recovery is not None else None)


def market_metrics(btc: list[Candle], alt: list[Candle], settings: MetricSettings,
                   bounds: tuple[float, float] | None) -> dict:
    alt_logs = [log(c.close) for c in alt]
    x, y = [[log1p((b.close - a.close) / a.close) for a, b in zip(series, series[1:])] for series in (btc, alt)]
    n = len(y)
    conditional = _conditional(x, y, settings)
    stability = []
    windows = min(n, settings.stability_windows)
    for i in range(windows):
        first, last = i * n // windows, (i + 1) * n // windows
        stability.append(dict(firstReturnOpenMs=alt[first + 1].open_ms, lastReturnOpenMs=alt[last].open_ms,
                              **_conditional(x[first:last], y[first:last], settings)))

    # Seed Wilder ATR at the first 14 measured bars, using the baseline close
    # only as the previous close. Divide the final ATR by the final trade close.
    true_ranges = [max(c.high - c.low, abs(c.high - p.close), abs(c.low - p.close))
                   for p, c in zip(alt, alt[1:])]
    atr = mean(true_ranges[:14])
    for value in true_ranges[14:]:
        atr += (value - atr) / 14
    trend = _fit(list(range(len(alt_logs))), alt_logs, 3)
    path = fsum(abs(value) for value in y)
    measured = alt[1:]
    range_metrics = None
    if bounds is not None:
        low, high = bounds
        below = [c.low < low for c in measured]
        above = [c.high > high for c in measured]
        inside = sum(not a and not b for a, b in zip(below, above))
        range_metrics = dict(lower=low, upper=high, fullyInsideBars=inside, fullyInsidePct=100 * inside / n,
                             lowerBreachBars=sum(below), upperBreachBars=sum(above),
                             closeInsidePct=100 * sum(low <= c.close <= high for c in measured) / n)
    return {
        **conditional, 'stability': stability, 'correlation': _correlation(x, y),
        'atr14Pct': atr / alt[-1].close * 100,
        'realizedDailyLogVolatilityPct': sqrt(fsum(r * r for r in y) / n * 24) * 100,
        'worst1hReturnPct': expm1(min(y)) * 100,
        'worst24hReturnPct': expm1(min(b - a for a, b in zip(alt_logs, alt_logs[24:]))) * 100,
        'driftPct': {f'{hours // 24}d': expm1(alt_logs[-1] - alt_logs[-1 - hours]) * 100 if n >= hours else None
                     for hours in (24, 168, 720)},
        'trendLogSlopePerHour': trend['beta'], 'trendR2': trend['r2'],
        'efficiencyRatio': abs(alt_logs[-1] - alt_logs[0]) / path if path else None,
        'drawdown': _drawdown(alt), 'range': range_metrics,
        'volume': dict(baseTotal=fsum(c.volume for c in measured), baseMedianPerHour=median(c.volume for c in measured),
                       quoteUsdtTotal=fsum(c.turnover for c in measured),
                       quoteUsdtMedianPerHour=median(c.turnover for c in measured)),
        'historicalSpread': None, 'historicalDepth': None,
    }


def _correlation(x: list[float], y: list[float]) -> float | None:
    a, b = mean(x), mean(y)
    dx, dy = [v - a for v in x], [v - b for v in y]
    scale = sqrt(fsum(v * v for v in dx)) * sqrt(fsum(v * v for v in dy))
    if scale == 0:
        return None
    return min(1.0, max(-1.0, fsum(u * v for u, v in zip(dx, dy)) / scale))
