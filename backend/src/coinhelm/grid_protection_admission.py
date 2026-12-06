"""shared Demo native-uncertainty admission guard (read-only).

An admitted Demo identity TP/SL change (ordinary LONG ``UPDATE_PROTECTION`` with a
``protection_request_id``) whose native outcome is not proven may already have reached, or may
still reach, the exchange. Its effect belongs to the NATIVE INSTRUMENT (user + Demo account +
symbol), not to the app strategy that sent it: the end of its Grid run (STOPPED, ERROR, ...), a
new run/cycle generation, a different strategy type or a flat/unchanged read are NOT proof that
the original request cannot arrive later.

Unresolved original (only an exact original command, never a tombstone):
  * status ERROR without the explicit durable ``native.state == NOT_SENT`` proof (UNCONFIRMED,
    including missing metadata), or
  * (exposure guards only) still PENDING/PROCESSING after its durable engine-entry marker
    (``native.state`` ENTERED/UNCONFIRMED), i.e. in flight with a possible native effect.
It is resolved only by that original itself: DONE through the existing reconciliation path, or the
explicit NOT_SENT proof. Nothing here resolves, replays, cancels, re-owns or edits anything, and no
run/account status is consulted for release.

Scope: same user, same Demo account (run AND account trading_mode DEMO), same symbol. Other symbols
and other accounts are unaffected. Legacy Live paths never carry an identity command and callers
only invoke this on Demo paths, so Live admission is unchanged. Reduce-only/stop/close/cleanup
paths never call it. This is an engineering safety rule, not an exchange fact; no numeric rule.
"""
from __future__ import annotations

from typing import Any, Iterable

_UNCONFIRMED_SQL = """(g.status='ERROR'
        AND COALESCE(g.protection_request_payload->'native'->>'state','')<>'NOT_SENT')"""
_IN_FLIGHT_SQL = """(g.status IN ('PENDING','PROCESSING')
        AND COALESCE(g.protection_request_payload->'native'->>'state','') IN ('ENTERED','UNCONFIRMED'))"""
_ORIGINAL_SQL = """g.command='UPDATE_PROTECTION' AND g.protection_request_id IS NOT NULL
      AND NOT COALESCE((g.protection_request_payload->>'sealed')::boolean, false)"""

_ACCOUNT_SQL = """SELECT g.id AS uncertain_command_id, g.run_id AS uncertain_run_id, g.symbol AS uncertain_symbol,
        g.status AS uncertain_status, g.protection_request_id AS uncertain_request_id
    FROM grid_commands g
    JOIN grid_runs r ON r.id=g.run_id
    JOIN exchange_connections a ON a.id=r.exchange_connection_id
    WHERE g.user_id=%s AND r.user_id=%s AND a.user_id=%s AND r.exchange_connection_id=%s
      AND r.trading_mode='DEMO' AND a.trading_mode='DEMO' AND g.symbol=ANY(%s)
      AND {original} AND ({states})
    ORDER BY g.id LIMIT 1"""

# Same guard keyed by the run that wants to open: covers every older/newer run of the SAME user + Demo
# account (any generation, any status) - never only the current run_id.
_RUN_SQL = """SELECT g.id AS uncertain_command_id, g.run_id AS uncertain_run_id, g.symbol AS uncertain_symbol,
        g.status AS uncertain_status, g.protection_request_id AS uncertain_request_id
    FROM grid_runs cur
    JOIN exchange_connections a ON a.id=cur.exchange_connection_id AND a.user_id=cur.user_id
    JOIN grid_runs r ON r.user_id=cur.user_id AND r.exchange_connection_id=cur.exchange_connection_id
      AND r.trading_mode='DEMO'
    JOIN grid_commands g ON g.run_id=r.id AND g.user_id=cur.user_id
    WHERE cur.id=%s AND cur.trading_mode='DEMO' AND a.trading_mode='DEMO' AND g.symbol=%s
      AND {original} AND ({states})
    ORDER BY g.id LIMIT 1"""


def _states(include_in_flight: bool) -> str:
    return _UNCONFIRMED_SQL + (' OR ' + _IN_FLIGHT_SQL if include_in_flight else '')


def entry_hold_text(symbol: str) -> str:
    """User-facing reason for a refused/held NEW exposure (display text only)."""
    return (f'A new entry on {symbol} on this Demo account is blocked: the exchange result of the previous TP/SL change for this coin is not confirmed, and the request may have reached the exchange. The end of the previous Grid session does not disprove this. Check the position and orders on the exchange; stopping and closing remain available.')


class NativeProtectionUncertain(ValueError):
    """Safe block before any native write for a new exposure on a held Demo instrument."""

    def __init__(self, message: str, row: dict[str, Any]):
        super().__init__(message)
        self.command_id = row.get('uncertain_command_id')
        self.symbol = row.get('uncertain_symbol')


def account_uncertainty(connection, user_id: str, account_id: str, symbols: Iterable[str], *,
                        include_in_flight: bool = True) -> dict[str, Any] | None:
    """First unresolved original Demo TP/SL change on this user + Demo account for any of `symbols`."""
    names = sorted({str(symbol).strip().upper() for symbol in symbols if str(symbol or '').strip()})
    if not names or not account_id:
        return None
    query = _ACCOUNT_SQL.format(original=_ORIGINAL_SQL, states=_states(include_in_flight))
    return connection.execute(query, (str(user_id), str(user_id), str(user_id), str(account_id), names)).fetchone()


def run_symbol_uncertainty(connection, run_id: str, symbol: str) -> dict[str, Any] | None:
    """Same guard for the Demo run that wants to open `symbol` (None for non-Demo runs)."""
    query = _RUN_SQL.format(original=_ORIGINAL_SQL, states=_states(True))
    return connection.execute(query, (str(run_id), str(symbol).strip().upper())).fetchone()


def require_no_native_uncertainty(connection, user_id: str, account_id: str, symbols: Iterable[str]) -> None:
    """Raise NativeProtectionUncertain (a ValueError) before any new Demo exposure on a held instrument."""
    held = account_uncertainty(connection, user_id, account_id, symbols)
    if held:
        raise NativeProtectionUncertain(entry_hold_text(held['uncertain_symbol']), held)
