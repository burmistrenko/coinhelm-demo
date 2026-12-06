"""Shared one-way USDT liquidation math for either position direction."""
from decimal import Decimal

ZERO = Decimal(0)


def num(value):
    value = Decimal(str(value))
    if not value.is_finite() or value < 0:
        raise ValueError('There is not enough confirmed numerical data.')
    return value


def position_direction(side):
    if side == 'Buy':
        return 1
    if side == 'Sell':
        return -1
    raise ValueError('The exchange did not confirm the side of the open position.')


def tier(brackets, notional):
    matches = [b for b in brackets if num(b['notionalFloor']) <= notional < num(b['notionalCap'])]
    if len(matches) != 1:
        raise ValueError('The exchange has not confirmed the maintenance margin tier for the new position size.')
    b = matches[0]
    rate, deduction = num(b['maintMarginRatio']), num(b['cum'])
    if not 0 < rate < 1:
        raise ValueError('Incorrect exchange maintenance margin.')
    return rate, deduction


def liquidation(quantity, cost, wallet, brackets, *, direction=1):
    if direction not in {-1, 1}:
        raise ValueError('Incorrect direction of liquidation calculation.')
    if direction == 1 and wallet >= cost:
        return ZERO
    for bracket in brackets:
        rate, deduction = num(bracket['maintMarginRatio']), num(bracket['cum'])
        if not 0 < rate < 1:
            raise ValueError('Incorrect exchange maintenance margin.')
        price = (direction * cost - wallet - deduction) / (quantity * (direction - rate))
        if price >= 0 and num(bracket['notionalFloor']) <= quantity * price < num(bracket['notionalCap']):
            return price
    raise ValueError('Unable to confirm liquidation calculation by exchange levels.')


def collateral_at_liquidation(quantity, cost, price, rate, deduction, *, direction):
    return direction * cost - quantity * price * (direction - rate) - deduction
