"""shared core of the Demo-only durable original identity of one per-coin SETTING save.

Configuration metadata only. This module never opens a native client, never calls an exchange, never
enqueues a command or a transfer, and never computes or changes an amount, threshold, buffer or reserve.

The algorithm was introduced by for the auto-margin ON/OFF setting and is now shared by every
Demo per-coin setting identity (auto-margin: `grid_auto_margin_policy_requests`, migration 0107;
downside protection: `grid_downside_policy_requests`, migration 0108). A feature binds it with a thin
`SettingRequestKind` (table, lock namespace, bound columns, texts) and its own existing admission/UPDATE.

One request UUID of one user is bound immutably to the reviewed account, run, coin, cycle generation, base
setting revision and the desired values, together with its definitive disposition:

    APPLIED  the feature's unchanged admission + UPDATE committed in the SAME transaction as this proof
    REFUSED  the existing account idle guard or the feature admission refused it (nothing written to the
             setting); non-executable tombstone
    SEALED   explicit user cancel of a never-admitted identity; non-executable tombstone

Serialization: identity advisory xact lock FIRST (key `<namespace>:<user>:<request>`; taken by nothing
else, in particular never the run advisory lock of the worker), then inside the feature admission the
existing grid_runs row FOR UPDATE -> grid_run_symbols row FOR UPDATE. Two copies of the same identity
serialize on the identity lock (the second replays the first); two distinct identities on the same base
revision serialize on the run/coin rows and the second one fails the revision CAS (REFUSED).

A stored original replays BEFORE the account idle guard (also while the account is busy); the guard runs
for a NEW identity only, on the SAME connection/transaction, before any setting write. A REFUSED proof is
inserted in the caller's transaction, which must COMMIT before the HTTP 409 is answered.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

from .grid_demo_settings_admission import DemoSettingRefused, OWNERSHIP_TEXT

APPLIED = 'APPLIED'
REFUSED = 'REFUSED'
SEALED = 'SEALED'

# Exact decimal text accepted for an identity-bound decimal value (dot only; the browser normalises a
# decimal comma before transport). Length bound = the existing reviewed TP/SL text bound (64): input
# validation only, never a rounding or truncation of an accepted value.
EXACT_DECIMAL = re.compile(r'\d+(\.\d+)?')
EXACT_DECIMAL_MAX_LENGTH = 64


class PolicyRequestConflict(ValueError):
    """The identity is already bound to a different account/run/coin/generation/revision/value."""


@dataclass(frozen=True)
class SettingRequestKind:
    """Thin binding of the shared identity algorithm to one setting feature. `table` and the column names
    are trusted module constants (never user input)."""
    action: str
    table: str
    lock_namespace: str
    bound_columns: tuple[tuple[str, str], ...]  # (binding key, column), in insert order
    binding_of: Callable[[dict], dict]
    conflict_text: str
    sealed_text: str


@dataclass(frozen=True)
class SettingRequestSteps:
    """The four storage steps of one identity (late-bound callables, so a feature can keep its historical
    module-level helpers)."""
    lock: Callable[[Any], None]
    existing: Callable[[Any], dict | None]
    owned: Callable[[Any], bool]
    record: Callable[[Any, str, dict], dict]


def canonical_decimal_text(value: Any) -> str:
    """Exact canonical text of a non-negative decimal WITHOUT float conversion and WITHOUT the ambient
    decimal context (no 28-digit rounding): '0.35' == '0.3500' == '00.35' -> '0.35'; '0.000' -> '0'.
    Accepts an exact decimal string or a finite Decimal; raises ValueError otherwise (bool/int/float are
    refused: no Number-based identity)."""
    if isinstance(value, str):
        if len(value) > EXACT_DECIMAL_MAX_LENGTH or not EXACT_DECIMAL.fullmatch(value):
            raise ValueError('not an exact decimal text')
        integer, _, fraction = value.partition('.')
    elif isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError('not a finite decimal')
        sign, digits, exponent = value.as_tuple()
        text = ''.join(str(d) for d in digits)
        if sign and text.strip('0'):
            raise ValueError('negative decimal')
        if len(text) + abs(exponent) > 4 * EXACT_DECIMAL_MAX_LENGTH:
            raise ValueError('decimal out of the accepted range')
        if exponent >= 0:
            integer, fraction = text + '0' * exponent, ''
        else:
            places = -exponent
            text = text.rjust(places + 1, '0')
            integer, fraction = text[:-places], text[-places:]
    else:
        raise ValueError('not an exact decimal')
    integer = integer.lstrip('0') or '0'
    fraction = fraction.rstrip('0')
    return f'{integer}.{fraction}' if fraction else integer


def setting_binding(account_id: Any, run_id: Any, symbol: str, cycle_generation: Any,
                    base_revision: Any, enabled: Any) -> dict:
    """Common immutable binding (UUID text lower case, symbol upper case, exact int/bool)."""
    if type(enabled) is not bool:
        raise ValueError('enabled must be a boolean')
    if type(base_revision) is not int or base_revision < 0:
        raise ValueError('policyRevision must be a non-negative integer')
    return {'accountId': str(account_id).lower(), 'runId': str(run_id).lower(),
            'symbol': str(symbol).strip().upper(), 'cycleGeneration': str(cycle_generation).lower(),
            'policyRevision': base_revision, 'enabled': enabled}


COMMON_BOUND_COLUMNS = (
    ('accountId', 'exchange_connection_id'), ('runId', 'run_id'), ('symbol', 'symbol'),
    ('cycleGeneration', 'cycle_generation'), ('policyRevision', 'base_revision'), ('enabled', 'enabled'),
)


def identity_lock(connection, kind: SettingRequestKind, user_id: str, request_id: str) -> None:
    connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',
                       (f'{kind.lock_namespace}:{user_id}:{request_id}',))


def existing_request(connection, kind: SettingRequestKind, user_id: str, request_id: str,
                     binding: dict) -> dict | None:
    row = connection.execute(f"""SELECT * FROM {kind.table}
        WHERE user_id=%s AND request_id=%s""", (str(user_id), str(request_id))).fetchone()
    if row and kind.binding_of(row) != binding:
        raise PolicyRequestConflict(kind.conflict_text)
    return row


def owned_demo_run(connection, user_id: str, binding: dict) -> bool:
    return connection.execute("""SELECT r.id FROM grid_runs r
        JOIN exchange_connections a ON a.id=r.exchange_connection_id AND a.user_id=r.user_id
        WHERE r.id=%s AND r.user_id=%s AND r.exchange_connection_id=%s
          AND r.trading_mode='DEMO' AND a.trading_mode='DEMO'""",
        (binding['runId'], str(user_id), binding['accountId'])).fetchone() is not None


def insert_request(connection, kind: SettingRequestKind, user_id: str, request_id: str, binding: dict,
                   disposition: str, outcome: dict) -> dict:
    """Insert the immutable proof row. `outcome` holds the disposition columns (applied_* / detail); a
    column not given keeps its NULL default."""
    columns = ['user_id', 'request_id', *(column for _key, column in kind.bound_columns), 'disposition', *outcome]
    values = [str(user_id), str(request_id), *(binding[key] for key, _column in kind.bound_columns),
              disposition, *outcome.values()]
    return connection.execute(
        f"INSERT INTO {kind.table} ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))}) RETURNING *",
        tuple(values)).fetchone()


def kind_steps(kind: SettingRequestKind, user_id: str, request_id: str, binding: dict) -> SettingRequestSteps:
    return SettingRequestSteps(
        lock=lambda connection: identity_lock(connection, kind, user_id, request_id),
        existing=lambda connection: existing_request(connection, kind, user_id, request_id, binding),
        owned=lambda connection: owned_demo_run(connection, user_id, binding),
        record=lambda connection, disposition, outcome: insert_request(
            connection, kind, user_id, request_id, binding, disposition, outcome),
    )


def admit_setting_request(connection, steps: SettingRequestSteps, *, apply: Callable[[Any], dict],
                          account_idle_refusal: Callable[[Any], str | None]) -> tuple[dict, bool]:
    """Admit one identified Demo setting save, atomically with its proof.

    Must run inside ONE transaction (`database.connect()`); returns (row, created). It does not raise for an
    admission refusal: the refusal is stored as a REFUSED tombstone in this transaction, so the caller must
    let the transaction COMMIT and only then answer 409. Raises PolicyRequestConflict for a different binding
    of the same identity and DemoSettingRefused(OWNERSHIP) for a run that is not an owned Demo run of the
    bound account (nothing written).

    `account_idle_refusal(connection)` is the caller's EXISTING account-level financial idle guard, evaluated
    on THIS connection after the identity lock and the replay lookup and BEFORE any setting write. `apply`
    is the feature's unchanged admission + UPDATE; it raises DemoSettingRefused before any write or returns
    the APPLIED outcome columns."""
    steps.lock(connection)
    existing = steps.existing(connection)
    if existing:
        return existing, False
    if not steps.owned(connection):
        raise DemoSettingRefused(OWNERSHIP_TEXT)
    busy = account_idle_refusal(connection)
    if busy:
        return steps.record(connection, REFUSED, {'detail': str(busy)}), True
    try:
        outcome = apply(connection)
    except DemoSettingRefused as exc:
        # The unchanged admission wrote nothing; bind the identity to its definitive refusal.
        return steps.record(connection, REFUSED, {'detail': str(exc)}), True
    return steps.record(connection, APPLIED, outcome), True


def seal_setting_request(connection, steps: SettingRequestSteps, *, sealed_text: str) -> dict:
    """Explicit user action after an unconfirmed send. Returns the stored original if it exists (an APPLIED
    save is never cancelled or reverted here); otherwise binds the identity to a SEALED non-executable
    tombstone so a late copy can never be admitted. No setting write, no native call."""
    steps.lock(connection)
    existing = steps.existing(connection)
    if existing:
        return existing
    if not steps.owned(connection):
        raise DemoSettingRefused(OWNERSHIP_TEXT)
    return steps.record(connection, SEALED, {'detail': sealed_text})


def find_setting_request(connection, kind: SettingRequestKind, *, user_id: str, account_id: str,
                         request_id: str) -> dict | None:
    """Read-only lookup scoped to user + selected Demo account. Independent of the active run, its status
    and any operation lock. No lock, no write, no native call."""
    return connection.execute(f"""SELECT p.*, r.status AS run_status
        FROM {kind.table} p
        JOIN grid_runs r ON r.id=p.run_id AND r.user_id=p.user_id
        JOIN exchange_connections a ON a.id=p.exchange_connection_id AND a.user_id=p.user_id
        WHERE p.user_id=%s AND p.exchange_connection_id=%s AND p.request_id=%s
          AND r.exchange_connection_id=p.exchange_connection_id
          AND r.trading_mode='DEMO' AND a.trading_mode='DEMO'""",
        (str(user_id), str(account_id), str(request_id))).fetchone()


def request_result_base(kind: SettingRequestKind, row: dict) -> dict:
    """Common exact proof fields of the bound identity (feature wrappers add their values/current)."""
    disposition = row['disposition']
    created = row.get('created_at')
    return dict(
        ok=True, action=kind.action, requestId=str(row['request_id']), accountId=str(row['exchange_connection_id']),
        runId=str(row['run_id']), symbol=row['symbol'], cycleGeneration=str(row['cycle_generation']),
        policyRevision=row['base_revision'], enabled=row['enabled'], disposition=disposition,
        appliedRevision=row['applied_revision'], refusal=row['detail'], sealed=disposition == SEALED,
        createdAt=created.isoformat() if hasattr(created, 'isoformat') else None, runStatus=row.get('run_status'),
    )
