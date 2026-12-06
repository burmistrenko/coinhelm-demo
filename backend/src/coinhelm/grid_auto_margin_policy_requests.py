"""Demo-only durable original identity of one auto-margin policy SETTING save.

Configuration metadata only. This module never opens a native client, never calls an exchange,
never enqueues a command or a transfer, and never computes or changes an amount, threshold or
reserve. A proof written here confirms ONLY that the per-coin ON/OFF setting was (or was not)
saved; it is never evidence of any margin transfer.

One request UUID of one user is bound immutably (table `grid_auto_margin_policy_requests`,
migration 0107) to the reviewed account, run, coin, cycle generation, base policy revision and
desired ON/OFF value, together with its definitive disposition:

    APPLIED  the unchanged admission + legacy UPDATE committed in the SAME transaction
    REFUSED  the existing account idle guard or the admission refused it (nothing written
             to the policy); non-executable
    SEALED   explicit user cancel of a never-admitted identity; non-executable

Serialization: identity advisory xact lock FIRST, then (inside `save_demo_auto_margin_policy`) the
existing grid_runs row FOR UPDATE -> grid_run_symbols row FOR UPDATE. The identity lock is taken
by nothing else, so it cannot invert the existing lock order. Two copies of the same identity
serialize on it (the second replays the first); two distinct identities on the same base revision
serialize on the run/coin rows and the second one fails the revision CAS (REFUSED).

A replay of the same identity with the same binding returns the stored original (also for a
tombstone); a different binding raises PolicyRequestConflict. A late copy after the run ended or
the cycle/revision changed replays its stored row, or - if it was never stored - is refused by the
unchanged admission (and that refusal is stored). It can never mutate a newer cycle/revision.
An identity whose run is not an owned Demo run of the selected account can never be admitted;
it is refused without a row (nothing to bind it to).

the algorithm lives in the shared core `grid_setting_policy_requests` (also used by the
downside-protection setting identity). This module is its thin auto-margin binding; table 0107, lock
key namespace, texts, public names, signatures and results are unchanged.
"""
from __future__ import annotations

from typing import Any, Callable

from .grid_demo_settings_admission import DemoSettingRefused, OWNERSHIP_TEXT, save_demo_auto_margin_policy  # noqa: F401
from .grid_setting_policy_requests import (
    APPLIED, COMMON_BOUND_COLUMNS, REFUSED, SEALED, PolicyRequestConflict, SettingRequestKind, SettingRequestSteps,
    admit_setting_request, existing_request, find_setting_request, identity_lock, insert_request, owned_demo_run,
    request_result_base, seal_setting_request, setting_binding,
)

__all__ = [
    'ACTION', 'APPLIED', 'REFUSED', 'SEALED', 'CONFLICT_TEXT', 'SEALED_TEXT', 'PolicyRequestConflict', 'KIND',
    'policy_binding', 'binding_of', 'admit_demo_auto_margin_policy', 'seal_demo_auto_margin_policy',
    'find_demo_auto_margin_policy_request', 'current_policy_of', 'policy_request_result',
]

ACTION = 'AUTO_MARGIN_POLICY'

CONFLICT_TEXT = 'This auto top-up setting save is already bound to different values. Refresh the card.'
SEALED_TEXT = 'Sending of the auto top-up setting was cancelled before the server accepted it. The setting was not changed.'


def policy_binding(account_id: Any, run_id: Any, symbol: str, cycle_generation: Any,
                   base_revision: Any, enabled: Any) -> dict:
    """Canonical immutable binding (UUID text lower case, symbol upper case, exact int/bool)."""
    return setting_binding(account_id, run_id, symbol, cycle_generation, base_revision, enabled)


def binding_of(row: dict) -> dict:
    return policy_binding(row['exchange_connection_id'], row['run_id'], row['symbol'],
                          row['cycle_generation'], row['base_revision'], row['enabled'])


KIND = SettingRequestKind(
    action=ACTION, table='grid_auto_margin_policy_requests', lock_namespace='auto-margin-policy-request',
    bound_columns=COMMON_BOUND_COLUMNS, binding_of=binding_of, conflict_text=CONFLICT_TEXT, sealed_text=SEALED_TEXT,
)


# Historical module-level helpers (kept: callers/tests reference them). Same SQL and lock key as the shared setting-request core.
def _identity_lock(connection, user_id: str, request_id: str) -> None:
    identity_lock(connection, KIND, user_id, request_id)


def _existing(connection, user_id: str, request_id: str, binding: dict) -> dict | None:
    return existing_request(connection, KIND, user_id, request_id, binding)


def _owned_demo_run(connection, user_id: str, binding: dict) -> bool:
    return owned_demo_run(connection, user_id, binding)


def _insert(connection, user_id: str, request_id: str, binding: dict, disposition: str,
            applied_revision: int | None, detail: str | None) -> dict:
    return insert_request(connection, KIND, user_id, request_id, binding, disposition,
                          {'applied_revision': applied_revision, 'detail': detail})


def _steps(user_id: str, request_id: str, binding: dict) -> SettingRequestSteps:
    # Late-bound to the module-level helpers above (resolved at call time).
    return SettingRequestSteps(
        lock=lambda connection: _identity_lock(connection, user_id, request_id),
        existing=lambda connection: _existing(connection, user_id, request_id, binding),
        owned=lambda connection: _owned_demo_run(connection, user_id, binding),
        record=lambda connection, disposition, outcome: _insert(
            connection, user_id, request_id, binding, disposition, outcome.get('applied_revision'), outcome.get('detail')),
    )


def admit_demo_auto_margin_policy(connection, *, user_id: str, request_id: str, binding: dict,
                                  account_idle_refusal: Callable[[Any], str | None]) -> tuple[dict, bool]:
    """Admit one identified Demo setting save, atomically with its proof (shared core algorithm).

    Must run inside ONE transaction (`database.connect()`); returns (row, created). It does not raise
    for an admission refusal: the refusal is stored as a REFUSED tombstone in this transaction, so the
    caller must let the transaction COMMIT and only then answer 409. Raises PolicyRequestConflict for a
    different binding of the same identity and DemoSettingRefused(OWNERSHIP) for a run that is not an
    owned Demo run of the bound account (nothing written).

    `account_idle_refusal(connection)` is the caller's EXISTING account-level financial idle guard
    (ADD_MARGIN / transfers / restorations ...), evaluated on THIS connection after the identity lock
    and the replay lookup and BEFORE any policy write. It returns the guard's refusal text or None. A
    busy account therefore yields a durable REFUSED proof (a late copy can never apply after the
    operation clears), while an already stored original still replays unchanged. The guard only reads;
    it takes no lock, so the existing lock order is unchanged."""
    def apply(connection_) -> dict:
        applied = save_demo_auto_margin_policy(
            connection_, user_id=str(user_id), account_id=binding['accountId'], run_id=binding['runId'],
            symbol=binding['symbol'], enabled=binding['enabled'], generation=binding['cycleGeneration'],
            revision=binding['policyRevision'])
        return {'applied_revision': applied['auto_margin_revision'], 'detail': None}
    return admit_setting_request(connection, _steps(user_id, request_id, binding), apply=apply,
                                 account_idle_refusal=account_idle_refusal)


def seal_demo_auto_margin_policy(connection, *, user_id: str, request_id: str, binding: dict) -> dict:
    """Explicit user action after an unconfirmed send. Returns the stored original if it exists (an
    APPLIED save is never cancelled or reverted here); otherwise binds the identity to a SEALED
    non-executable tombstone so a late copy can never be admitted. No policy write, no native call."""
    return seal_setting_request(connection, _steps(user_id, request_id, binding), sealed_text=SEALED_TEXT)


def find_demo_auto_margin_policy_request(connection, *, user_id: str, account_id: str, request_id: str) -> dict | None:
    """Read-only lookup scoped to user + selected Demo account. Independent of the active run, its
    status and any operation lock. No lock, no write, no native call."""
    return find_setting_request(connection, KIND, user_id=user_id, account_id=account_id, request_id=request_id)


def current_policy_of(connection, row: dict) -> dict | None:
    """Plain read of the bound coin's CURRENT setting (may be newer than the original)."""
    return connection.execute("""SELECT status, cycle_generation, auto_margin_enabled, auto_margin_revision
        FROM grid_run_symbols WHERE run_id=%s AND symbol=%s""", (str(row['run_id']), row['symbol'])).fetchone()


def policy_request_result(row: dict, current: dict | None) -> dict:
    """Exact proof of the bound identity. The client resolves its stored original ONLY when every
    bound field matches. `current` is the coin's setting at read time: an APPLIED original whose
    revision is no longer current must not be presented as the current setting."""
    result = request_result_base(KIND, row)
    result['current'] = None if not current else dict(
        runId=str(row['run_id']), cycleGeneration=str(current['cycle_generation']),
        enabled=bool(current['auto_margin_enabled']), revision=current['auto_margin_revision'],
        status=current['status'])
    if row['disposition'] == APPLIED:
        # Same keys as the legacy success body, taken from the ORIGINAL (not from a newer revision).
        result.update(auto_margin_enabled=row['enabled'], auto_margin_revision=row['applied_revision'])
    return result
