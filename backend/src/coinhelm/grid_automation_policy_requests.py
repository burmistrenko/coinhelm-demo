"""Demo-only durable original identity of one ordinary LONG Grid automation SETTING save.

Thin binding of the shared identity core (`grid_setting_policy_requests`,) to the existing
automation-controls save (`grid_automation.update_controls_on`, admission), for BOTH switches
(`shift` and `extra_sell`). Configuration metadata only: no native client, no exchange call, no command, no
order amendment. A proof written here confirms ONLY that the per-coin switch setting was (or was not) saved; it
never proves a native shift/amendment/extra SELL (the unchanged worker keeps reacting to the setting).

One request UUID of one user is bound immutably (table `grid_automation_policy_requests`, migration 0110) to the
reviewed account, run, coin, cycle generation, base automation revision, the control ('shift' | 'extra_sell')
and the desired strict boolean. APPLIED rows additionally store the COMPLETE controls map actually persisted by
the unchanged UPDATE (read back from its RETURNING in the same transaction) and the applied revision.

Admission of a new identity, in ONE transaction (shared core order): identity advisory lock -> stored original
replay (before any busy/run/status check) -> owned Demo run -> (no account-wide guard: the automation save keeps
its OWN existing per-run/per-coin guard) -> the UNCHANGED save on the same connection: SET LOCAL lock_timeout 5s ->
existing run advisory lock (same key as the worker) -> lock_timeout 0 -> run row -> coin row admission ->
SOURCE_PAIRS / in-flight pencil / generation+revision checks -> the same UPDATE, shift-state reset, manual-pin
release and single grid_automation_changes INSERT -> APPLIED proof.

Known pre-write refusals (admission, SOURCE_PAIRS, pencil, stale CAS) are DemoSettingRefused and are stored as a
REFUSED tombstone that commits before the 409. The transient pre-write BUSY (advisory lock timeout) is
`AutomationBusy`: NOT caught here, the whole transaction rolls back (no proof, no setting write) and the
identity stays unknown, so the same UUID can still be admitted exactly once later. Anything else rolls back.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

from psycopg.types.json import Jsonb

from .grid_demo_settings_admission import DemoSettingRefused
from .grid_setting_policy_requests import (
    APPLIED, COMMON_BOUND_COLUMNS, PolicyRequestConflict, SettingRequestKind,  # noqa: F401
    admit_setting_request, find_setting_request, kind_steps, request_result_base, seal_setting_request,
    setting_binding,
)

ACTION = 'AUTOMATION_POLICY'
TABLE = 'grid_automation_policy_requests'
CONTROLS = ('shift', 'extra_sell')  # same values as grid_automation.CONTROLS / GridAutomationRequest.control
# Storage range of the bigint proof columns (applied = base + 1 must fit). Input range only, never a rounding.
REVISION_MAX = 9223372036854775806

CONFLICT_TEXT = 'This Grid automation setting save is already bound to other values. Refresh the card.'
SEALED_TEXT = 'The Grid automation setting send was cancelled before the server accepted it. The setting is unchanged.'


def exact_control(control: Any) -> str:
    """Exact control identity: 'shift' or 'extra_sell' (no case folding, no aliases)."""
    if type(control) is not str or control not in CONTROLS:
        raise ValueError("control must be 'shift' or 'extra_sell'")
    return control


def automation_binding(account_id: Any, run_id: Any, symbol: str, cycle_generation: Any, base_revision: Any,
                       control: Any, enabled: Any) -> dict:
    """Canonical immutable binding: common fields (strict bool enabled) + exact control."""
    if type(base_revision) is int and base_revision > REVISION_MAX:
        raise ValueError('revision out of the storable range')
    binding = setting_binding(account_id, run_id, symbol, cycle_generation, base_revision, enabled)
    binding['control'] = exact_control(control)
    return binding


def binding_of(row: dict) -> dict:
    return automation_binding(row['exchange_connection_id'], row['run_id'], row['symbol'], row['cycle_generation'],
                              row['base_revision'], row['control'], row['enabled'])


KIND = SettingRequestKind(
    action=ACTION, table=TABLE, lock_namespace='automation-policy-request',
    bound_columns=COMMON_BOUND_COLUMNS + (('control', 'control'),),
    binding_of=binding_of, conflict_text=CONFLICT_TEXT, sealed_text=SEALED_TEXT,
)


def no_account_idle_refusal(_connection) -> None:
    """The automation save has no account-wide idle guard ( scope is its own run/coin admission)."""
    return None


def admit_demo_automation_policy(connection, *, user_id: str, request_id: str, binding: dict,
                                 account_idle_refusal: Callable[[Any], str | None] = no_account_idle_refusal,
                                 ) -> tuple[dict, bool]:
    """Admit one identified Demo automation save atomically with its proof (shared core; see
    `admit_setting_request`). Returns (row, created); a known refusal is a committed REFUSED tombstone.
    Raises AutomationBusy (transaction must roll back; nothing stored) for the transient pre-write BUSY."""
    from .grid_automation import update_controls_on

    def apply(connection_) -> dict:
        payload = SimpleNamespace(symbol=binding['symbol'], control=binding['control'], enabled=binding['enabled'],
                                  cycle_generation=binding['cycleGeneration'], revision=binding['policyRevision'])
        # The unchanged save on THIS transaction. Its three known pre-write refusals and the admission
        # raise DemoSettingRefused (same texts) before any write; AutomationBusy and everything else propagate.
        applied = update_controls_on(connection_, {'id': binding['runId']}, str(user_id), payload,
                                     account_id=binding['accountId'], refused=DemoSettingRefused)
        # The complete map persisted by the UPDATE (its RETURNING). The table CHECK requires both switches as
        # booleans and the bound switch equal to `enabled`; a violation rolls the whole save back.
        return {'applied_revision': applied['automation_revision'],
                'applied_controls': Jsonb(applied['automation_controls'])}
    return admit_setting_request(connection, kind_steps(KIND, user_id, request_id, binding), apply=apply,
                                 account_idle_refusal=account_idle_refusal)


def seal_demo_automation_policy(connection, *, user_id: str, request_id: str, binding: dict) -> dict:
    """Explicit seal of a never-admitted identity; returns an existing original unchanged (never reverts)."""
    return seal_setting_request(connection, kind_steps(KIND, user_id, request_id, binding), sealed_text=SEALED_TEXT)


def find_demo_automation_policy_request(connection, *, user_id: str, account_id: str, request_id: str) -> dict | None:
    """Read-only lookup scoped to user + selected Demo account; independent of the active run/status/locks."""
    return find_setting_request(connection, KIND, user_id=user_id, account_id=account_id, request_id=request_id)


def current_automation_policy_of(connection, row: dict) -> dict | None:
    """Plain read of the bound coin's CURRENT automation setting (may be newer than the original). The worker's
    shift progress is deliberately not part of it: it is never a setting change."""
    return connection.execute("""SELECT status, cycle_generation, automation_controls, automation_revision
        FROM grid_run_symbols WHERE run_id=%s AND symbol=%s""", (str(row['run_id']), row['symbol'])).fetchone()


def known_controls(value: Any) -> dict:
    """Per switch: the stored boolean, or None = UNKNOWN (missing map/key or a non-boolean value is never an
    implicit False)."""
    source = value if isinstance(value, dict) else {}
    return {key: source[key] if type(source.get(key)) is bool else None for key in CONTROLS}


def applied_controls_of(row: dict) -> dict | None:
    """The exact complete map stored by an APPLIED proof (all keys as persisted); None otherwise."""
    value = row.get('applied_controls')
    return dict(value) if row['disposition'] == APPLIED and isinstance(value, dict) else None


def automation_request_result(row: dict, current: dict | None) -> dict:
    """Exact proof of the bound identity. `control`/`enabled` = the requested switch and value; `appliedControls`
    = the complete map actually persisted by the original save (APPLIED only, else null); `current` = the coin's
    setting at read time with per-switch booleans or null = unknown (an old original is never presented as
    current). APPLIED also carries the legacy success keys {ok, automation_controls, automation_revision} taken
    from the ORIGINAL."""
    result = request_result_base(KIND, row)
    applied = applied_controls_of(row)
    controls = known_controls(current['automation_controls']) if current else None
    result.update(
        control=row['control'],
        appliedControls=applied,
        current=None if not current else dict(
            runId=str(row['run_id']), cycleGeneration=str(current['cycle_generation']),
            enabled=controls[row['control']], controls=controls,
            revision=current['automation_revision'], status=current['status']),
    )
    if applied is not None:
        result.update(automation_controls=dict(applied), automation_revision=row['applied_revision'])
    return result
