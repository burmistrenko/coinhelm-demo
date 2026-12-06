"""Opening freeze — protect the position before the grid's own opening orders.

Owner decisionwhile the native distance to liquidation is 3% or
less, the grid freezes its own opening orders (orders that would enlarge the
position).  They stay visible with a waiting status and are placed again by
the grid itself on the very same levels and lot once the distance is above 5%.
Closing orders, TP and SL are never touched.

One rule for LONG, SHORT and Neutral.  This module only decides; adapters
(grid_long_freeze, grid_neutral_freeze) own their tables and exchange calls.
The state is stored in the database, so a restart keeps a freeze in force; a
freeze is released only by a fresh native position read above the resume
threshold (or a flat position).
"""
from datetime import datetime, timezone
from decimal import ROUND_DOWN, Decimal

POLICY = 'OPENING_FREEZE_V1'
FREEZE_PCT = Decimal('3')
RESUME_PCT = Decimal('5')
WAIT_TEXT = ('Frozen to protect the position: 3% or less to liquidation. It will be placed again automatically — at the same price and lot — once the margin exceeds 5%.')


def distance(position, *, allow_short):
    """Fresh native distance to liquidation in percent, or None when unproved."""
    from .grid_auto_margin import liquidation_facts
    try:
        return liquidation_facts(position, allow_short=allow_short)[3]
    except (ValueError, ArithmeticError, TypeError, KeyError):
        return None


def frozen(state):
    return bool(state and state.get('frozen'))


def next_state(current, pct, *, side, flat):
    """Return the state to store (None = not frozen).

    * flat position: nothing to protect, release;
    * no proved distance: keep whatever is stored (never resume blind);
    * not frozen and distance <= 3%: freeze;
    * frozen and distance > 5%: release;
    * otherwise keep, refreshing the observed distance.
    """
    if flat:
        return None
    if pct is None:
        return current
    if not frozen(current):
        if pct <= FREEZE_PCT:
            return dict(frozen=True, side=side, distancePct=str(pct.quantize(Decimal('.01'))),
                        freezePct=str(FREEZE_PCT), resumePct=str(RESUME_PCT),
                        since=datetime.now(timezone.utc).isoformat(), message=WAIT_TEXT)
        return None
    if pct > RESUME_PCT:
        return None
    return {**current, 'side': side, 'distancePct': str(pct.quantize(Decimal('.01')))}


def transition(current, new):
    """'FREEZE', 'RESUME' or None."""
    if frozen(new) and not frozen(current):
        return 'FREEZE'
    if frozen(current) and not frozen(new):
        return 'RESUME'
    return None


# --- Step 4: move the freed collateral into position margin ---
# While frozen, the grid adds to the position margin at most what is left of its
# OWN budget (budget minus what the exchange already holds for this coin) and
# never more than the free cash after every other strategy's reservation.
# One transfer per freeze; a refused/unknown answer is never repeated blindly.
SOURCE = 'OPENING_FREEZE'
MIN_TOPUP = Decimal('1')
RETRY_SECONDS = 60


def needs_topup(state, now=None):
    if not frozen(state):
        return False
    transfer = state.get('marginTransfer')
    if not transfer:
        return True
    if transfer.get('status') != 'NONE':
        return False
    try:
        checked = datetime.fromisoformat(transfer['checkedAt'])
    except (KeyError, TypeError, ValueError):
        return True
    return ((now or datetime.now(timezone.utc)) - checked).total_seconds() >= RETRY_SECONDS


def topup_amount(budget, held, available):
    """(amount, None) to transfer now, or (None, reason in plain words)."""
    if held is None:
        return None, 'The exchange has not confirmed how much of the grid budget is already in the position; the margin transfer is waiting.'
    if available is None:
        return None, 'The exchange has not confirmed free USDT; the margin transfer is waiting.'
    headroom = max(Decimal(0), Decimal(str(budget)) - Decimal(str(held)))
    amount = min(headroom, max(Decimal(0), Decimal(str(available)))).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
    if amount < MIN_TOPUP:
        return None, 'No free grid budget for margin: it is already in the position or reserved by other strategies.'
    return amount, None


def skipped(state, reason):
    return {**state, 'marginTransfer': {'status': 'NONE', 'reason': reason,
                                        'checkedAt': datetime.now(timezone.utc).isoformat()}}


def sent(state, amount, attempt_id):
    return {**state, 'marginTransfer': {'status': 'SENT', 'amountUsdt': str(amount), 'attemptId': attempt_id,
                                        'sentAt': datetime.now(timezone.utc).isoformat()}}


def available_excluding(native_free, reserved_total, own_remaining):
    """Free cash after every other strategy's reservation (own reservation excluded)."""
    if native_free is None or reserved_total is None:
        return None
    from .trading_budget import available_after_reservations
    return available_after_reservations(native_free, max(Decimal(0), Decimal(str(reserved_total)) - Decimal(str(own_remaining))))
