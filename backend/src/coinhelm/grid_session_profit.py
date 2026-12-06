"""Shared profit thresholds for a Grid session."""

from decimal import Decimal


def evaluate(current, risk, previous_peak, activation_pct, retention_pct, giveback_pct, enough_target):
    peak = current if previous_peak is None else max(previous_peak, current)
    activation = risk * Decimal(str(activation_pct)) / 100
    giveback = risk * Decimal(str(giveback_pct)) / 100
    retained = peak * Decimal(str(retention_pct)) / 100
    floor = max(retained, peak - giveback)
    armed = risk > 0 and peak >= activation
    enough = enough_target is not None and current >= Decimal(str(enough_target))
    return peak, floor, armed, enough
