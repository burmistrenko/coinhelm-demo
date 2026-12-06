"""Demo-only durable original identity of one downside-protection SETTING save.

Thin binding of the shared identity core (`grid_setting_policy_requests`, introduced by for
auto-margin) to the existing ordinary LONG downside ON/OFF + profit-buffer save. Configuration metadata
only: no native client, no exchange call, no command, no transfer, no amount/threshold/buffer computed.
A proof written here confirms ONLY that the per-coin setting was (or was not) saved; it is never evidence
of a native protective close (the existing worker keeps reacting to the existing policy as before).

One request UUID of one user is bound immutably (table `grid_downside_policy_requests`, migration 0108) to
the reviewed account, run, coin, cycle generation, base downside revision, desired ON/OFF and the EXACT
requested profit buffer (canonical decimal text, no float, no 28-digit context rounding: '0.35' and
'0.3500' are the same intent). APPLIED rows additionally store the buffer value actually persisted by the
unchanged UPDATE (read back in the same transaction): the existing column precision/rounding is NOT
changed here, so when it differs from the requested text the proof shows both values truthfully.

Admission of a new identity: the existing account idle guard, then the unchanged
`save_demo_downside_policy` (owned Demo run row FOR UPDATE -> coin row FOR UPDATE, RUNNING-only coin,
competing-command check, generation + revision CAS). No run advisory lock.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable

from .grid_demo_settings_admission import save_demo_downside_policy
from .grid_setting_policy_requests import (
    APPLIED, COMMON_BOUND_COLUMNS, PolicyRequestConflict, SettingRequestKind,  # noqa: F401
    admit_setting_request, canonical_decimal_text, find_setting_request, kind_steps, request_result_base,
    seal_setting_request, setting_binding,
)

ACTION = 'DOWNSIDE_POLICY'
TABLE = 'grid_downside_policy_requests'

CONFLICT_TEXT = 'This downside-exit protection save is already bound to different values. Refresh the card.'
SEALED_TEXT = 'Sending of the downside-exit protection setting was cancelled before the server accepted it. The setting was not changed.'

# Existing accepted range of the profit buffer (GridDownsidePolicyRequest: ge=0, le=100); unchanged.
_BUFFER_MAX = Decimal(100)


def downside_binding(account_id: Any, run_id: Any, symbol: str, cycle_generation: Any, base_revision: Any,
                     enabled: Any, profit_buffer_pct: Any) -> dict:
    """Canonical immutable binding: common fields + exact canonical profit buffer text."""
    binding = setting_binding(account_id, run_id, symbol, cycle_generation, base_revision, enabled)
    buffer = canonical_decimal_text(profit_buffer_pct)
    if Decimal(buffer) > _BUFFER_MAX:  # exact comparison (Decimal compare never rounds)
        raise ValueError('profitBufferPct out of range')
    binding['profitBufferPct'] = buffer
    return binding


def binding_of(row: dict) -> dict:
    return downside_binding(row['exchange_connection_id'], row['run_id'], row['symbol'], row['cycle_generation'],
                            row['base_revision'], row['enabled'], row['profit_buffer_pct'])


KIND = SettingRequestKind(
    action=ACTION, table=TABLE, lock_namespace='downside-policy-request',
    bound_columns=COMMON_BOUND_COLUMNS + (('profitBufferPct', 'profit_buffer_pct'),),
    binding_of=binding_of, conflict_text=CONFLICT_TEXT, sealed_text=SEALED_TEXT,
)


def admit_demo_downside_policy(connection, *, user_id: str, request_id: str, binding: dict,
                               account_idle_refusal: Callable[[Any], str | None]) -> tuple[dict, bool]:
    """Admit one identified Demo downside save atomically with its proof (shared core; see
    `admit_setting_request`). Returns (row, created); a refusal is a committed REFUSED tombstone."""
    def apply(connection_) -> dict:
        applied = save_demo_downside_policy(
            connection_, user_id=str(user_id), account_id=binding['accountId'], run_id=binding['runId'],
            symbol=binding['symbol'], enabled=binding['enabled'],
            # Exact requested value (Decimal from text is exact); the existing column rules apply unchanged.
            profit_buffer_pct=Decimal(binding['profitBufferPct']),
            generation=binding['cycleGeneration'], revision=binding['policyRevision'])
        persisted = connection_.execute("""SELECT downside_profit_buffer_pct FROM grid_run_symbols
            WHERE run_id=%s AND symbol=%s""", (binding['runId'], binding['symbol'])).fetchone()
        return {'applied_revision': applied['downside_protection_revision'],
                'applied_profit_buffer_pct': persisted['downside_profit_buffer_pct']}
    return admit_setting_request(connection, kind_steps(KIND, user_id, request_id, binding), apply=apply,
                                 account_idle_refusal=account_idle_refusal)


def seal_demo_downside_policy(connection, *, user_id: str, request_id: str, binding: dict) -> dict:
    """Explicit seal of a never-admitted identity; returns an existing original unchanged (never reverts)."""
    return seal_setting_request(connection, kind_steps(KIND, user_id, request_id, binding), sealed_text=SEALED_TEXT)


def find_demo_downside_policy_request(connection, *, user_id: str, account_id: str, request_id: str) -> dict | None:
    """Read-only lookup scoped to user + selected Demo account; independent of the active run/status/locks."""
    return find_setting_request(connection, KIND, user_id=user_id, account_id=account_id, request_id=request_id)


def current_downside_policy_of(connection, row: dict) -> dict | None:
    """Plain read of the bound coin's CURRENT downside setting (may be newer than the original)."""
    return connection.execute("""SELECT status, cycle_generation, downside_protection_enabled,
            downside_profit_buffer_pct, downside_protection_revision
        FROM grid_run_symbols WHERE run_id=%s AND symbol=%s""", (str(row['run_id']), row['symbol'])).fetchone()


def _buffer_text(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return canonical_decimal_text(value if isinstance(value, (Decimal, str)) else Decimal(str(value)))
    except (ValueError, ArithmeticError):
        return None


def downside_request_result(row: dict, current: dict | None) -> dict:
    """Exact proof of the bound identity. `profitBufferPct` is the requested canonical text;
    `appliedProfitBufferPct` the value actually persisted by the original save (APPLIED only);
    `current` the coin's setting at read time (an old original is never presented as current)."""
    result = request_result_base(KIND, row)
    result.update(
        profitBufferPct=row['profit_buffer_pct'],
        appliedProfitBufferPct=_buffer_text(row.get('applied_profit_buffer_pct')),
        current=None if not current else dict(
            runId=str(row['run_id']), cycleGeneration=str(current['cycle_generation']),
            enabled=bool(current['downside_protection_enabled']),
            profitBufferPct=_buffer_text(current['downside_profit_buffer_pct']),
            revision=current['downside_protection_revision'], status=current['status']),
    )
    if row['disposition'] == APPLIED:
        # Same key as the legacy success body ({ok, symbol, downside_protection_revision}), from the ORIGINAL.
        result.update(downside_protection_revision=row['applied_revision'])
    return result
