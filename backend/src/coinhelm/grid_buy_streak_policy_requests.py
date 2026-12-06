"""Demo-only durable original identity of one BUY-streak limit SETTING save.

Thin binding of the shared identity core (`grid_setting_policy_requests`,) to the existing
ordinary LONG BUY-streak limit save (`grid_buy_streak.save_policy_on`, admission). Configuration
metadata only: no native client, no exchange call, no command, no order, no pause/resume. A proof written here
confirms ONLY that the per-coin limit setting was (or was not) saved; it never proves a native BUY pause,
resumption, count or protection health (the existing worker supervision keeps reacting to the setting).

One request UUID of one user is bound immutably (table `grid_buy_streak_policy_requests`, migration 0109) to
the reviewed account, run, coin, cycle generation, base BUY-streak revision and the desired limit: an exact
integer 1..2147483647, or null = OFF (`enabled` is derived: limit is not null). No float, no rounding, no new
numerical rule. APPLIED rows additionally store the limit actually persisted by the unchanged UPDATE (read back
in the same transaction); the table requires it to equal the requested limit.

Admission of a new identity, in ONE transaction (shared core order): identity advisory lock -> stored original
replay (before any busy/run check) -> owned Demo run -> the existing account idle guard -> the UNCHANGED save on
the same connection: SET LOCAL lock_timeout 5s -> existing run advisory lock (same key as the worker, kept) ->
 run row -> coin row admission -> generation/revision check -> the same UPDATE + one CONFIG event ->
APPLIED proof. Known refusals (account busy, admission, stale generation/revision) are raised as
DemoSettingRefused BEFORE any write and stored as a REFUSED tombstone; anything else rolls everything back.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

from .grid_demo_settings_admission import DemoSettingRefused
from .grid_setting_policy_requests import (
    APPLIED, COMMON_BOUND_COLUMNS, PolicyRequestConflict, SettingRequestKind,  # noqa: F401
    admit_setting_request, find_setting_request, kind_steps, request_result_base, seal_setting_request,
    setting_binding,
)

ACTION = 'BUY_STREAK_POLICY'
TABLE = 'grid_buy_streak_policy_requests'
LIMIT_MAX = 2147483647  # existing accepted range of GridBuyStreakPolicyRequest.limit (gt=0, le=2147483647); unchanged

CONFLICT_TEXT = 'This save of the BUY pause after purchases without a sale is already bound to other values. Refresh the card.'
SEALED_TEXT = 'The send of the setting for pausing BUY after purchases without a sale was cancelled before the server accepted it. The setting is unchanged.'


def exact_limit(limit: Any) -> int | None:
    """Exact limit identity: None (OFF) or a Python int 1..2147483647. bool/float/str/Decimal are refused
    (no coercion, no rounding)."""
    if limit is None:
        return None
    if type(limit) is not int or not 1 <= limit <= LIMIT_MAX:
        raise ValueError('limit must be null or an integer 1..2147483647')
    return limit


def buy_streak_binding(account_id: Any, run_id: Any, symbol: str, cycle_generation: Any, base_revision: Any,
                       limit: Any) -> dict:
    """Canonical immutable binding: common fields (enabled = limit is not null) + exact limit."""
    exact = exact_limit(limit)
    binding = setting_binding(account_id, run_id, symbol, cycle_generation, base_revision, exact is not None)
    binding['limit'] = exact
    return binding


def binding_of(row: dict) -> dict:
    binding = buy_streak_binding(row['exchange_connection_id'], row['run_id'], row['symbol'], row['cycle_generation'],
                                 row['base_revision'], row['limit_value'])
    if binding['enabled'] is not row['enabled']:  # also enforced by the table CHECK
        raise ValueError('inconsistent stored binding')
    return binding


KIND = SettingRequestKind(
    action=ACTION, table=TABLE, lock_namespace='buy-streak-policy-request',
    bound_columns=COMMON_BOUND_COLUMNS + (('limit', 'limit_value'),),
    binding_of=binding_of, conflict_text=CONFLICT_TEXT, sealed_text=SEALED_TEXT,
)


def admit_demo_buy_streak_policy(connection, *, user_id: str, request_id: str, binding: dict,
                                 account_idle_refusal: Callable[[Any], str | None]) -> tuple[dict, bool]:
    """Admit one identified Demo BUY-streak save atomically with its proof (shared core; see
    `admit_setting_request`). Returns (row, created); a known refusal is a committed REFUSED tombstone."""
    from .grid_buy_streak import save_policy_on

    def apply(connection_) -> dict:
        payload = SimpleNamespace(symbol=binding['symbol'], cycle_generation=binding['cycleGeneration'],
                                  revision=binding['policyRevision'], limit=binding['limit'])
        # The unchanged save on THIS transaction. Its stale check raises DemoSettingRefused (same text) before
        # any write; admission refusals already are DemoSettingRefused. Nothing else is caught here.
        applied = save_policy_on(connection_, {'id': binding['runId']}, payload, user_id=str(user_id),
                                 account_id=binding['accountId'], stale_error=DemoSettingRefused)
        persisted = connection_.execute("""SELECT buy_streak_limit, buy_streak_revision FROM grid_run_symbols
            WHERE run_id=%s AND symbol=%s""", (binding['runId'], binding['symbol'])).fetchone()
        return {'applied_revision': applied['buy_streak_revision'], 'applied_limit': persisted['buy_streak_limit']}
    return admit_setting_request(connection, kind_steps(KIND, user_id, request_id, binding), apply=apply,
                                 account_idle_refusal=account_idle_refusal)


def seal_demo_buy_streak_policy(connection, *, user_id: str, request_id: str, binding: dict) -> dict:
    """Explicit seal of a never-admitted identity; returns an existing original unchanged (never reverts)."""
    return seal_setting_request(connection, kind_steps(KIND, user_id, request_id, binding), sealed_text=SEALED_TEXT)


def find_demo_buy_streak_policy_request(connection, *, user_id: str, account_id: str, request_id: str) -> dict | None:
    """Read-only lookup scoped to user + selected Demo account; independent of the active run/status/locks."""
    return find_setting_request(connection, KIND, user_id=user_id, account_id=account_id, request_id=request_id)


def current_buy_streak_policy_of(connection, row: dict) -> dict | None:
    """Plain read of the bound coin's CURRENT BUY-streak setting (may be newer than the original). The worker's
    count/state is deliberately not part of it: it is never a setting change."""
    return connection.execute("""SELECT status, cycle_generation, buy_streak_limit, buy_streak_revision
        FROM grid_run_symbols WHERE run_id=%s AND symbol=%s""", (str(row['run_id']), row['symbol'])).fetchone()


def buy_streak_request_result(row: dict, current: dict | None) -> dict:
    """Exact proof of the bound identity. `limit` = requested limit (int or null = OFF); `appliedLimit` = the
    limit actually persisted by the original save (APPLIED only, else null); `current` = the coin's setting at
    read time (an old original is never presented as current). APPLIED also carries the legacy success keys
    {ok, buy_streak_limit, buy_streak_revision} taken from the ORIGINAL."""
    result = request_result_base(KIND, row)
    applied = row['disposition'] == APPLIED
    result.update(
        limit=row['limit_value'],
        appliedLimit=row['applied_limit'] if applied else None,
        current=None if not current else dict(
            runId=str(row['run_id']), cycleGeneration=str(current['cycle_generation']),
            enabled=current['buy_streak_limit'] is not None, limit=current['buy_streak_limit'],
            revision=current['buy_streak_revision'], status=current['status']),
    )
    if applied:
        result.update(buy_streak_limit=row['applied_limit'], buy_streak_revision=row['applied_revision'])
    return result
