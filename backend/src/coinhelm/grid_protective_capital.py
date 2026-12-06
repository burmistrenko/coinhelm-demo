"""Classify confirmed protection as collateral, never new trading capital.

Sender journals, not native USER_ADJUST labels, distinguish automatic protection
from owner additions. Inherited reseed references are not additional sends.
"""
from decimal import Decimal


def protective_totals(transfers, reseeds):
    def amount(value):
        value = Decimal(str(value))
        if not value.is_finite() or value < 0:
            raise ValueError('The amount of protective margin top-up has not been confirmed.')
        return value
    guard = sum((amount(r['amount_usdt']) for r in transfers if r['status'] == 'CONFIRMED'), Decimal(0))
    reseed = sum((amount(r['proof']['marginProtection']['quote']['marginUsdt']) for r in reseeds
                  if r['proof'].get('marginProtection', {}).get('confirmed') is True), Decimal(0))
    return dict(guard=guard, reseed=reseed, total=guard+reseed)


CAPITAL_POLICY = 'EXCLUDE_AUTOMATIC_PROTECTION_V1'
