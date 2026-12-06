"""Demo-only durable original identity of one ordinary LONG manual ADD_MARGIN.

Transport identity / admission only. This module never opens a native client, never computes or rounds an
amount, never changes a reservation, budget, threshold or the worker's native transfer engine. The financial
identity of an admitted transfer stays the existing `grid_commands.id`; migration 0111 only adds the nullable
metadata columns `margin_request_id` / `margin_request_payload` (immutable once set).

One request UUID of one user is bound immutably to the reviewed account, run, coin, cycle generation and the
EXACT reviewed quote amount text (canonical decimal, the existing 4-decimal round-down of the quote is not
touched). Same UUID + same binding returns the same original row (pending, DONE, after the run ended, after
a restart); same UUID + another binding is a conflict; one UUID is one operation forever.

Admission order (ONE transaction, `admit_margin_request`):
  1. identity advisory xact lock `margin-request:<user>:<request>` (taken by nothing else);
  2. replay / conflict lookup of the identity;
  3. owned Demo run of the bound account;
  4. account-scoped advisory xact lock `margin-account:<user>:<account>` and then the existing worker run
     advisory lock, both through the existing bounded `wait_grid_run_lock` helper (no new timeout value);
  5. the caller's EXISTING account idle guard on THIS connection, then a lock-free context read;
  6. the caller's fresh server quote (network; only advisory locks are held, no row lock);
  7. exact amount equality fresh quote == binding, idle guard again on THIS connection, then the run / coin
     rows FOR UPDATE, exact generation / status / stop-intent / competing-command checks and the enqueue.
Two copies of one identity serialize on (1) (the second replays the first). Two distinct identities of one
account serialize on (4) and the second one is refused by the idle guard of (5) or (7), which already sees the
first PENDING ADD_MARGIN. A refusal of a NEW identity raises MarginRequestRefused; the transaction rolls back
and the caller records a durable REFUSED tombstone in a new transaction (same as the TP/SL pattern).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from psycopg.types.json import Jsonb

from .grid_setting_policy_requests import canonical_decimal_text, owned_demo_run

ACTION = 'ADD_MARGIN'
SEALED = 'SEALED'      # explicit user cancel of a never-admitted identity (non-executable tombstone)
REFUSED = 'REFUSED'    # server refused this identity before admission (non-executable tombstone)
METADATA_KEYS = frozenset({'sealed', 'disposition'})
BINDING_KEYS = ('accountId', 'runId', 'symbol', 'cycleGeneration', 'amountUsdt')

# PRESERVED legacy manual-margin availability (NOT the TP/SL lifecycle): the existing
# GridRepository.active_run statuses STARTING/RUNNING/STOPPING (a stop intent / stop_requested alone does
# not block), and the existing active_symbol rule that excludes only terminal coin statuses. The identity
# adds only the exact run/account/generation/amount binding; it never narrows when a top-up is allowed.
RUN_STATUSES = ['STARTING', 'RUNNING', 'STOPPING']
TERMINAL_SYMBOL_STATUSES = ['STOPPED', 'STOPPED_BY_SL', 'ERROR']
# Only a pending ADD_MARGIN of the same coin (already refused by the existing account idle guard) is
# re-checked under the row locks; pending stop/close/restart/STOP_ALL alone add no new margin block.
COMPETING_SYMBOL_COMMANDS = ['ADD_MARGIN']
# Durable transfer states of an identified original after which no native call is ever made again.
NO_REPLAY_STATES = frozenset({'ACCEPTED', 'SUBMITTING', 'UNCERTAIN', 'REJECTED'})

SYMBOL_RE = re.compile(r'[A-Z0-9]{3,30}')

CONFLICT_TEXT = 'This margin top-up is already bound to different values. Calculate the top-up again.'
DRIFT_TEXT = 'The top-up amount changed after the calculation. Calculate the top-up again.'
CONTEXT_TEXT = 'Calculate the margin top-up again: the cycle and the calculated amount are not confirmed.'
MALFORMED_TEXT = 'Invalid margin top-up amount.'
DEMO_ONLY_TEXT = 'Margin top-up checks are available only on the selected Demo account.'
LEGACY_DEMO_TEXT = 'Refresh the page before adding margin on Demo: operation confirmation is required.'
OWNERSHIP_TEXT = 'Grid session not found on the selected Demo account.'
RUN_TEXT = 'The Grid session changed or has ended. Calculate the top-up again.'
SYMBOL_TEXT = 'The cycle changed or the coin has ended. Calculate the top-up again.'
COMPETING_TEXT = 'Wait for the previous operation on this coin to finish.'
NOT_FOUND_TEXT = 'The margin top-up has not been found yet. It was not sent again.'
SEALED_TEXT = ('The margin top-up submission was cancelled: the server had not accepted it, so it will no longer be accepted. No transfer was made for it.')
REFUSED_DEFAULT_TEXT = 'The margin top-up was not accepted. Calculate the top-up again.'


class MarginRequestConflict(Exception):
    """The identity is already bound to a different account/run/coin/generation/amount."""


class MarginRequestRefused(Exception):
    """A NEW identity was refused before admission (nothing enqueued). `status` = HTTP status to answer."""

    def __init__(self, detail: str, status: int = 409):
        super().__init__(detail)
        self.detail, self.status = str(detail), status


# ---- binding ----------------------------------------------------------------------------------------
def amount_text(value: Any) -> str:
    """Exact canonical text of a positive decimal (exact string or finite Decimal; no float, no rounding)."""
    text = canonical_decimal_text(value)
    if text == '0':
        raise ValueError('amount must be positive')
    return text


def margin_request_binding(account_id: Any, run_id: Any, symbol: Any, generation: Any, reviewed_amount: Any) -> dict:
    """Immutable binding (UUID text lower case, symbol upper case, exact canonical amount text).
    Raises ValueError for a malformed value (the caller answers 422, nothing is stored)."""
    normalized = str(symbol or '').strip().upper()
    if not SYMBOL_RE.fullmatch(normalized):
        raise ValueError('symbol')
    if not isinstance(reviewed_amount, str):
        raise ValueError('reviewed amount must be the exact quote text')
    return {'accountId': str(account_id).lower(), 'runId': str(run_id).lower(), 'symbol': normalized,
            'cycleGeneration': str(generation).lower(), 'amountUsdt': amount_text(reviewed_amount)}


def binding_of(row: dict | None) -> dict | None:
    saved = (row or {}).get('margin_request_payload')
    if not isinstance(saved, dict):
        return None
    return {key: value for key, value in saved.items() if key not in METADATA_KEYS}


def disposition_of(row: dict | None) -> str | None:
    """SEALED/REFUSED for a non-executable tombstone, None for a real (admitted) command."""
    saved = (row or {}).get('margin_request_payload')
    if not isinstance(saved, dict) or not saved.get('sealed'):
        return None
    return str(saved.get('disposition') or SEALED)


def margin_outcome(row: dict) -> str:
    """Exact lifecycle of the original as the browser must distinguish it. Uses only the existing durable
    `status` + `margin_transfer_state` of the admitted command (the worker commits SUBMITTING before the native
    call, so a NULL state in ERROR is proof that no native transfer was sent for this command).
      SEALED / REFUSED  non-executable tombstone (never admitted)
      PENDING           admitted, native transfer not started
      ACCEPTED          native transfer acknowledged, command not finished yet
      DONE              command finished WITH the durable native acknowledgement (state ACCEPTED)
      NOT_SENT          ERROR before any native transfer
      REJECTED          ERROR: the exchange explicitly rejected the transfer
      UNCONFIRMED       the transfer may have reached the exchange (SUBMITTING/UNCERTAIN), or the durable
                        state contradicts the status (e.g. DONE without ACCEPTED); never a release
    """
    disposition = disposition_of(row)
    if disposition:
        return disposition
    status, state = row.get('status'), row.get('margin_transfer_state')
    if status == 'DONE':
        # An identified original only finishes DONE after the worker committed ACCEPTED; any other state is
        # contradictory/missing native proof and is never presented as a completed transfer.
        return 'DONE' if state == 'ACCEPTED' else 'UNCONFIRMED'
    if state in ('SUBMITTING', 'UNCERTAIN'):
        return 'UNCONFIRMED'
    if state == 'ACCEPTED':
        return 'ACCEPTED'
    if status in ('PENDING', 'PROCESSING'):
        return 'PENDING'
    if status == 'ERROR' and state is None:
        return 'NOT_SENT'
    if status == 'ERROR' and state == 'REJECTED':
        return 'REJECTED'
    return 'UNCONFIRMED'


def margin_request_result(row: dict) -> dict:
    """Exact proof of the bound identity: the client accepts it only when requestId, account, run, coin,
    generation, amount AND commandId equal its stored original."""
    binding = binding_of(row) or {}
    disposition = disposition_of(row)
    return dict(ok=True, action=ACTION, commandId=row['id'], status=row['status'], outcome=margin_outcome(row),
                transferState=row.get('margin_transfer_state'), error=row.get('error_text'),
                symbol=row.get('symbol'),
                requestId=str(row['margin_request_id']) if row.get('margin_request_id') else None,
                accountId=binding.get('accountId'), runId=binding.get('runId'),
                cycleGeneration=binding.get('cycleGeneration'), amountUsdt=binding.get('amountUsdt'),
                sealed=disposition is not None, disposition=disposition, runStatus=row.get('run_status'))


# ---- storage ----------------------------------------------------------------------------------------
def identity_lock(connection, user_id: str, request_id: str) -> None:
    connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (f'margin-request:{user_id}:{request_id}',))


def account_lock_key(user_id: str, account_id: str) -> str:
    return f'margin-account:{user_id}:{account_id}'


def existing_request(connection, user_id: str, request_id: str, binding: dict) -> dict | None:
    row = connection.execute("""SELECT * FROM grid_commands WHERE user_id=%s AND margin_request_id=%s""",
                             (str(user_id), str(request_id))).fetchone()
    if row and (row['command'] != ACTION or binding_of(row) != binding):
        raise MarginRequestConflict(CONFLICT_TEXT)
    return row


def request_owner(database, user_id: str, request_id: str) -> dict | None:
    """Any binding of this identity for this user (any account): replay/conflict check before admission."""
    with database.connect() as connection:
        return connection.execute("""SELECT * FROM grid_commands WHERE user_id=%s AND margin_request_id=%s""",
                                  (str(user_id), str(request_id))).fetchone()


def find_request(database, user_id: str, account_id: str, request_id: str) -> dict | None:
    """Read-only lookup scoped to user + selected Demo account; works after the run ended. No lock, no write,
    no quote, no native client."""
    with database.connect() as connection:
        return connection.execute("""SELECT g.*, r.status AS run_status FROM grid_commands g
            JOIN grid_runs r ON r.id=g.run_id AND r.user_id=g.user_id
            JOIN exchange_connections a ON a.id=r.exchange_connection_id AND a.user_id=g.user_id
            WHERE g.user_id=%s AND g.margin_request_id=%s AND g.command='ADD_MARGIN'
              AND r.exchange_connection_id=%s AND g.margin_request_payload->>'accountId'=%s
              AND r.trading_mode='DEMO' AND a.trading_mode='DEMO'""",
            (str(user_id), str(request_id), str(account_id), str(account_id).lower())).fetchone()


def _context_refusal(connection, user_id: str, binding: dict, *, lock: bool) -> str | None:
    """Exact run/coin context of a NEW identity. `lock=False`: plain reads before the network quote;
    `lock=True`: the same checks with run row then coin row FOR UPDATE (existing Demo admission order)."""
    suffix = ' FOR UPDATE' if lock else ''
    # Legacy availability preserved: run STARTING/RUNNING/STOPPING (stop_requested is NOT a margin block).
    run = connection.execute(f"""SELECT id FROM grid_runs WHERE id=%s AND user_id=%s
        AND exchange_connection_id=%s AND trading_mode='DEMO' AND status=ANY(%s){suffix}""",
        (binding['runId'], str(user_id), binding['accountId'], RUN_STATUSES)).fetchone()
    if not run:
        return RUN_TEXT
    # Legacy active_symbol: any non-terminal coin status; the identity adds only the exact bound generation.
    target = connection.execute(f"""SELECT symbol FROM grid_run_symbols WHERE run_id=%s AND symbol=%s
        AND cycle_generation=%s AND NOT (status=ANY(%s)){suffix}""",
        (binding['runId'], binding['symbol'], binding['cycleGeneration'], TERMINAL_SYMBOL_STATUSES)).fetchone()
    if not target:
        return SYMBOL_TEXT
    pending = connection.execute("""SELECT g.id FROM grid_commands g JOIN grid_runs r ON r.id=g.run_id
        WHERE r.user_id=%s AND r.exchange_connection_id=%s AND g.status IN ('PENDING','PROCESSING')
          AND g.symbol=%s AND g.command=ANY(%s)
        LIMIT 1""", (str(user_id), binding['accountId'], binding['symbol'], COMPETING_SYMBOL_COMMANDS)).fetchone()
    return COMPETING_TEXT if pending else None


def admit_margin_request(database, grids, user_id: str, request_id: str, binding: dict, *,
                         quote: Callable[[], dict], idle_refusal: Callable[[Any], str | None]) -> dict:
    """Bind one identity to exactly one ADD_MARGIN command, atomically (see the module docstring).

    Returns the original row (replay) or the newly admitted row. Raises MarginRequestConflict for another
    binding of the same identity and MarginRequestRefused for a refused NEW identity (nothing written; the
    transaction rolls back). `quote()` is the caller's existing fresh server quote and must itself raise
    MarginRequestRefused on a quote/funds refusal. `idle_refusal(connection)` is the caller's EXISTING account
    idle guard evaluated on THIS connection; it returns the refusal text or None."""
    from .multi_grid import wait_grid_run_lock
    with database.connect() as connection:
        identity_lock(connection, user_id, request_id)
        existing = existing_request(connection, user_id, request_id, binding)
        if existing:
            return existing
        if not owned_demo_run(connection, user_id, binding):
            raise MarginRequestRefused(OWNERSHIP_TEXT)
        try:
            wait_grid_run_lock(connection, account_lock_key(user_id, binding['accountId']))
            wait_grid_run_lock(connection, binding['runId'])
        except ValueError as exc:  # existing bounded wait expired (transaction is aborted: roll back)
            raise MarginRequestRefused(str(exc)) from exc
        busy = idle_refusal(connection)
        if busy:
            raise MarginRequestRefused(busy)
        refusal = _context_refusal(connection, user_id, binding, lock=False)
        if refusal:
            raise MarginRequestRefused(refusal)
        fresh = quote()
        try:
            fresh_amount = amount_text(Decimal(str((fresh or {}).get('amountUsdt'))))
        except (ValueError, ArithmeticError, InvalidOperation) as exc:
            raise MarginRequestRefused(DRIFT_TEXT) from exc
        if fresh_amount != binding['amountUsdt']:
            raise MarginRequestRefused(DRIFT_TEXT)
        busy = idle_refusal(connection)
        if busy:
            raise MarginRequestRefused(busy)
        refusal = _context_refusal(connection, user_id, binding, lock=True)
        if refusal:
            raise MarginRequestRefused(refusal)
        command_id = grids.enqueue(user_id, binding['runId'], ACTION, symbol=binding['symbol'],
                                   amount_usdt=fresh['amountUsdt'], exchange_connection_id=binding['accountId'],
                                   connection=connection)
        return connection.execute("""UPDATE grid_commands SET margin_request_id=%s, margin_request_payload=%s
            WHERE id=%s RETURNING *""", (str(request_id), Jsonb(binding), command_id)).fetchone()


def tombstone_margin_request(database, user_id: str, request_id: str, binding: dict, disposition: str,
                             text: str) -> dict:
    """Return the original command if the identity is already bound; otherwise durably bind it to a
    non-executable row (status ERROR, no amount, never claimed by the worker, no native client). A late copy
    of the original then replays this row and can never be admitted. Raises MarginRequestConflict for another
    binding and MarginRequestRefused(OWNERSHIP) when the run is not an owned Demo run of the account."""
    with database.connect() as connection:
        identity_lock(connection, user_id, request_id)
        existing = existing_request(connection, user_id, request_id, binding)
        if existing:
            return existing
        if not owned_demo_run(connection, user_id, binding):
            raise MarginRequestRefused(OWNERSHIP_TEXT)
        return connection.execute("""INSERT INTO grid_commands
            (user_id, exchange_connection_id, run_id, command, symbol, status, error_text, processed_at,
             margin_request_id, margin_request_payload)
            VALUES (%s,%s,%s,'ADD_MARGIN',%s,'ERROR',%s,now(),%s,%s) RETURNING *""",
            (str(user_id), binding['accountId'], binding['runId'], binding['symbol'], text, str(request_id),
             Jsonb({**binding, 'sealed': True, 'disposition': disposition}))).fetchone()


def seal_margin_request(database, user_id: str, request_id: str, binding: dict) -> dict:
    """Explicit user action after an unconfirmed send: the original if it exists (an admitted transfer is
    never cancelled here and no native action is taken), otherwise a SEALED tombstone."""
    return tombstone_margin_request(database, user_id, request_id, binding, SEALED, SEALED_TEXT)


def refuse_margin_request(database, user_id: str, request_id: str, binding: dict, text: str) -> dict:
    """Durable exact-ID refusal of a NEW identity (or its original, if a concurrent copy was admitted)."""
    return tombstone_margin_request(database, user_id, request_id, binding, REFUSED,
                                    str(text or REFUSED_DEFAULT_TEXT))


# ---- worker -----------------------------------------------------------------------------------------
UNCONFIRMED_WORKER_TEXT = 'Margin top-up not confirmed; resubmission blocked.'
REJECTED_WORKER_TEXT = 'The margin top-up was already rejected by the exchange; resubmitting this operation is blocked.'
# Whole literals (one catalog entry each; the browser translates a received message as a unit).
IDENTITY_WORKER_TEXT = ('The margin top-up was not completed: the original top-up is not confirmed. No transfer was sent to the exchange.')
SNAPSHOT_WORKER_TEXT = ('The margin top-up was not completed: the execution data does not match the original top-up. No transfer was sent to the exchange.')
RUN_WORKER_TEXT = 'The margin top-up was not completed: the Grid session has ended. No transfer was sent to the exchange.'
GENERATION_WORKER_TEXT = ('The margin top-up was not completed: the cycle changed after confirmation. No transfer was sent to the exchange.')
SYMBOL_WORKER_TEXT = 'The margin top-up was not completed: the coin has ended. No transfer was sent to the exchange.'
TERMINAL_WORKER_TEXT = ('The margin top-up has already finished; resubmitting this operation is blocked. The saved result is unchanged.')


class MarginCommandTerminal(RuntimeError):
    """the DURABLE original is already terminal (ERROR/DONE without a native ACK, incl. NOT_SENT,
    a tombstone or a contradictory DONE). A stale PENDING/PROCESSING execution snapshot can never revive it: no
    native client, and the caller leaves the durable row (status, error text, transfer state) exactly as recorded
    - rewriting it could turn a contradictory DONE into a false NOT_SENT."""


def _same_id(left: Any, right: Any) -> bool:
    return left is not None and right is not None and str(left).lower() == str(right).lower()


def _snapshot_matches(command: dict, saved: dict, binding: dict) -> bool:
    """The PASSED execution snapshot (what `_add_margin` would send) must equal the durable original exactly:
    a changed in-memory amount/coin/run/user/account can never transfer under a verified identity."""
    amount = command.get('amount_usdt')
    if isinstance(amount, bool) or not isinstance(amount, (Decimal, str)):
        return False  # floats/ints are never the exact durable amount (no rounding, no guessing)
    return (command.get('command') == ACTION
            and _same_id(command.get('margin_request_id'), saved.get('margin_request_id'))
            and _same_id(command.get('user_id'), saved.get('user_id'))
            and _same_id(command.get('run_id'), saved.get('run_id'))
            and _same_id(command.get('run_id'), binding['runId'])
            and _same_id(command.get('exchange_connection_id'), saved.get('exchange_connection_id'))
            and _same_id(command.get('exchange_connection_id'), binding['accountId'])
            and command.get('symbol') == saved.get('symbol') == binding['symbol']
            and amount_text(Decimal(str(amount))) == binding['amountUsdt']
            and Decimal(str(amount)) == Decimal(str(saved['amount_usdt'])))


def validate_margin_command(database, command: dict) -> dict | None:
    """Worker admission of an identity-bound Demo ADD_MARGIN (under the existing run lock, after the existing
    ACCEPTED/SUBMITTING/UNCERTAIN no-replay checks and BEFORE any native client).

    Durable no-replay first: the DURABLE transfer state of the original (not the in-memory snapshot) is
    re-read; ACCEPTED returns None (caller finishes without a native call), SUBMITTING/UNCERTAIN block, and an
    explicit REJECTED is terminal for this UUID (never re-sent after a crash/reclaim).

    Then the stored command must still be exactly its bound original (account/run/coin/amount, Demo
    run+account of the same user), the PASSED execution snapshot must equal that original, the run must be in
    the preserved legacy margin statuses STARTING/RUNNING/STOPPING and the coin must still be in the bound
    cycle generation with a non-terminal status (legacy active_symbol). Returns the saved original row, whose
    values the caller uses for the native call. Raises RuntimeError (ERROR with the transfer state untouched),
    or MarginCommandTerminal when the durable status is already terminal (the row is left untouched).
    Legacy commands (no identity, incl. Live) never reach this function."""
    with database.connect() as connection:
        saved = connection.execute("""SELECT g.*, r.status AS run_status, r.stop_requested,
                r.user_id AS run_user_id, r.exchange_connection_id AS run_account_id, r.trading_mode AS run_mode,
                a.user_id AS account_user_id, a.trading_mode AS account_mode
            FROM grid_commands g
            JOIN grid_runs r ON r.id=g.run_id
            JOIN exchange_connections a ON a.id=r.exchange_connection_id
            WHERE g.id=%s AND g.command='ADD_MARGIN' AND g.margin_request_id=%s""",
            (command['id'], command.get('margin_request_id'))).fetchone()
        state = (saved or {}).get('margin_transfer_state')
        if state == 'ACCEPTED':
            return None
        if state in ('SUBMITTING', 'UNCERTAIN'):
            raise RuntimeError(UNCONFIRMED_WORKER_TEXT)
        if state == 'REJECTED':
            raise RuntimeError(REJECTED_WORKER_TEXT)
        if state is not None:
            raise RuntimeError(UNCONFIRMED_WORKER_TEXT)  # unknown durable state: never a send
        # the durable STATUS must still be executable (claimed PROCESSING, or PENDING). A stored ERROR
        # (NOT_SENT / tombstone) or DONE (without the native ACK: contradictory) is terminal for this UUID even if
        # the passed snapshot still says PENDING/PROCESSING; it is never sent and never rewritten.
        if saved and saved.get('status') not in ('PENDING', 'PROCESSING'):
            raise MarginCommandTerminal(TERMINAL_WORKER_TEXT)
        binding = binding_of(saved)
        try:
            exact = bool(saved and binding and disposition_of(saved) is None
                         and tuple(sorted(binding)) == tuple(sorted(BINDING_KEYS))
                         and str(saved['user_id']) == str(command['user_id'])
                         and str(saved['run_user_id']) == str(saved['user_id'])
                         and str(saved['account_user_id']) == str(saved['user_id'])
                         and saved['run_mode'] == 'DEMO' and saved['account_mode'] == 'DEMO'
                         and binding['accountId'] == str(saved['exchange_connection_id']).lower()
                         and binding['accountId'] == str(saved['run_account_id']).lower()
                         and binding['runId'] == str(saved['run_id']).lower()
                         and binding['symbol'] == saved['symbol']
                         and saved['amount_usdt'] is not None
                         and amount_text(Decimal(str(saved['amount_usdt']))) == binding['amountUsdt'])
        except (ValueError, ArithmeticError, InvalidOperation):
            exact = False
        if not exact:
            raise RuntimeError(IDENTITY_WORKER_TEXT)
        try:
            same = _snapshot_matches(command, saved, binding)
        except (ValueError, ArithmeticError, InvalidOperation, KeyError, TypeError):
            same = False
        if not same:
            raise RuntimeError(SNAPSHOT_WORKER_TEXT)
        if saved['run_status'] not in RUN_STATUSES:
            raise RuntimeError(RUN_WORKER_TEXT)
        row = connection.execute("""SELECT status, cycle_generation FROM grid_run_symbols
            WHERE run_id=%s AND symbol=%s""", (saved['run_id'], saved['symbol'])).fetchone()
        if not row or str(row['cycle_generation']).lower() != binding['cycleGeneration']:
            raise RuntimeError(GENERATION_WORKER_TEXT)
        if row['status'] in TERMINAL_SYMBOL_STATUSES:
            raise RuntimeError(SYMBOL_WORKER_TEXT)
        return saved
