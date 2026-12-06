"""Demo-only admission for per-coin Grid setting saves (auto-margin policy).

Database-only. This module never opens a native client, never calls an exchange, never
enqueues a command and never computes or changes an amount, threshold or reserve. It only
decides whether an explicit user save of an existing per-coin setting may be committed.

Serialization (same lock order as the existing Demo command admissions
`enqueue_stop_request`, `enqueue_symbol_action_request`, `enqueue_protection_request`,
the PAUSE/RESUME_BUYS path of `enqueue` and the worker's `begin_confirmed_stop`):

    grid_runs row FOR UPDATE  ->  grid_run_symbols target row FOR UPDATE

Every Demo STOP_ALL / symbol-action / TP-SL admission and the worker's transition to
STOPPING take the run row (and/or the target symbol row) with FOR UPDATE, so a save either
commits before such an admission (the command then sees the new revision) or sees the
committed command/stop flag and is refused. The run ADVISORY lock is deliberately NOT taken:
the worker acquires it with pg_try_advisory_xact_lock and would skip a money-protection tick
for this run while it is held.

Scope of a refusal is the target only: the exact run (STOP_ALL / stop flag / run status) and
the exact coin of that run (pending or processing command for that coin). Other coins of the
same run and other accounts are unaffected. A refusal writes nothing; recovery is a fresh
explicit save with fresh generation/revision, never an automatic retry.

Read-only availability (`demo_setting_availability`, old name `demo_auto_margin_availability` kept):
the Grid state response carries, for Demo runs only, the same predicates evaluated with plain lock-free
SELECTs so the UI can show the setting as read-only with the refusal text. It is advisory (the read can
race); the locked admission above remains the authoritative guard.

the existing downside-protection ON/OFF/profit-buffer save uses the SAME run/coin admission
(`save_demo_downside_policy`, same locks and lock order, same run/pending predicates) with its own
existing target rule (coin RUNNING only) and its existing unchanged UPDATE/CAS statement. Its read-only
facts (`downside_save_available` / `downside_save_reason`) come from the same three SELECTs.

the existing BUY-streak limit save (`grid_buy_streak.save_policy`) uses the SAME run/coin
admission (`admit_demo_buy_streak_setting` -> `_admit_demo_setting`) for Demo runs only, with its own
existing target rule (coin RUNNING only) and its existing unchanged UPDATE/CONFIG event. That save keeps its
existing run advisory lock (taken FIRST, as by the worker) and lock_timeout; the row admission runs after it
inside the same transaction (advisory -> run row -> coin row). This module itself still takes no advisory
lock. Its read-only facts (`buy_streak_save_available` / `buy_streak_save_reason`) come from the same three
SELECTs; the auto-margin and downside facts are unchanged.

the existing automation-controls save (`grid_automation.update_controls`, shift / extra_sell) uses
the SAME run/coin admission (`admit_demo_automation_setting` -> `_admit_demo_setting`) for Demo runs only, with
its own existing target rule (coin RUNNING only) and its existing stale text. Like the caller keeps its
existing run advisory lock (taken FIRST) and runs this admission after it on the same transaction, before any
query or write. The SOURCE_PAIRS shift refusal stays a shift-only guard of the caller (not a general fact here:
extra_sell remains admissible). Read-only facts (`automation_save_available` / `automation_save_reason`) come
from the same three SELECTs; the auto-margin, downside and BUY-streak facts are unchanged.
"""
from __future__ import annotations

from typing import Any

ADMISSIBLE_RUN_STATUSES = ('STARTING', 'RUNNING')
AUTO_MARGIN_SYMBOL_STATUSES = ('RUNNING', 'POSITION_ONLY')
# the existing downside UPDATE already admits only a RUNNING coin (unchanged rule).
DOWNSIDE_SYMBOL_STATUSES = ('RUNNING',)
# the existing BUY-streak save already admits only a RUNNING coin (unchanged rule).
BUY_STREAK_SYMBOL_STATUSES = ('RUNNING',)
# the existing automation-controls UPDATE already admits only a RUNNING coin (unchanged rule).
AUTOMATION_SYMBOL_STATUSES = ('RUNNING',)

# Existing translated texts (reused, not new wording).
OWNERSHIP_TEXT = 'The Grid session has changed. Refresh the confirmation.'
STOPPING_TEXT = 'The session is already stopping or has completed.'
PENDING_TEXT = 'Management is temporarily unavailable: wait for the current grid operation to complete.'
STALE_TEXT = 'The cycle or auto margin setting changed. Refresh the card.'
# Existing refusal text of the legacy downside save route (unchanged wording).
DOWNSIDE_STALE_TEXT = 'The cycle has changed or protective closure has already begun. Update your card.'
# Existing refusal text of the BUY-streak save (`grid_buy_streak.save_policy`, unchanged wording).
BUY_STREAK_STALE_TEXT = 'The BUY protection cycle or setting has changed. Update your card.'
# Existing refusal text of the automation-controls save (`grid_automation.update_controls`, unchanged wording).
AUTOMATION_STALE_TEXT = 'The cycle or settings have changed. Update your card.'


class DemoSettingRefused(ValueError):
    """Refusal of a Demo setting save; nothing was written."""


def run_refusal(run: dict | None) -> str | None:
    """Shared run-level predicate (ownership / stop flag / run status). None = admissible."""
    if not run:
        return OWNERSHIP_TEXT
    if run['stop_requested'] or run['status'] not in ADMISSIBLE_RUN_STATUSES:
        return STOPPING_TEXT
    return None


def target_refusal(target: dict | None) -> str | None:
    """Shared target-coin predicate (status allows an auto-margin save). None = admissible."""
    if not target or target['status'] not in AUTO_MARGIN_SYMBOL_STATUSES:
        return STALE_TEXT
    return None


def downside_target_refusal(target: dict | None) -> str | None:
    """ target-coin predicate of a downside save (existing rule: RUNNING only)."""
    if not target or target['status'] not in DOWNSIDE_SYMBOL_STATUSES:
        return DOWNSIDE_STALE_TEXT
    return None


def buy_streak_target_refusal(target: dict | None) -> str | None:
    """ target-coin predicate of a BUY-streak save (existing rule: RUNNING only)."""
    if not target or target['status'] not in BUY_STREAK_SYMBOL_STATUSES:
        return BUY_STREAK_STALE_TEXT
    return None


def automation_target_refusal(target: dict | None) -> str | None:
    """ target-coin predicate of an automation-controls save (existing rule: RUNNING only)."""
    if not target or target['status'] not in AUTOMATION_SYMBOL_STATUSES:
        return AUTOMATION_STALE_TEXT
    return None


def demo_setting_availability(connection, *, user_id: str, run_id: Any) -> dict[str, dict] | None:
    """read-only, lock-free availability facts for the Grid state response.

    Returns None for a non-Demo (Live/legacy) run, so the state response is unchanged there.
    For a Demo run returns, for every symbol of the run,
      {'auto_margin_save_available': bool, 'auto_margin_save_reason': str | None,
       'downside_save_available': bool, 'downside_save_reason': str | None,
       'buy_streak_save_available': bool, 'buy_streak_save_reason': str | None,
       'automation_save_available': bool, 'automation_save_reason': str | None}
    evaluated with the same predicates as `save_demo_auto_margin_policy` / `save_demo_downside_policy` /
    `admit_demo_buy_streak_setting` / `admit_demo_automation_setting` (run_refusal, target_refusal /
    downside_target_refusal / buy_streak_target_refusal / automation_target_refusal and the competing-command
    rule of `competing_command`). The auto-margin, downside and BUY-streak facts are computed exactly as before
. The automation fact covers the shared run/coin admission only; the shift-only SOURCE_PAIRS and
    pencil guards of the save remain in the caller/UI (extra_sell stays admissible for SOURCE_PAIRS).
    Exactly three plain SELECTs per call (run, symbols, all PENDING/PROCESSING commands of the run):
    no FOR UPDATE, no advisory lock, no native call, no write. A database error propagates to the
    caller (explicit state failure, never an implicit "available"). Advisory only: the result can be
    stale by the time of a save, so the save transaction remains the authoritative guard."""
    run = connection.execute("""SELECT r.status, r.stop_requested, r.trading_mode,
            a.trading_mode AS account_trading_mode
        FROM grid_runs r
        LEFT JOIN exchange_connections a ON a.id=r.exchange_connection_id AND a.user_id=r.user_id
        WHERE r.id=%s AND r.user_id=%s""", (str(run_id), str(user_id))).fetchone()
    if not run or run['trading_mode'] != 'DEMO':
        return None
    run_reason = OWNERSHIP_TEXT if run['account_trading_mode'] != 'DEMO' else run_refusal(run)
    targets = connection.execute('SELECT symbol, status FROM grid_run_symbols WHERE run_id=%s',
                                 (str(run_id),)).fetchall()
    commands = connection.execute("""SELECT command, symbol FROM grid_commands
        WHERE run_id=%s AND status IN ('PENDING','PROCESSING')""", (str(run_id),)).fetchall()
    stop_all = any(row['command'] == 'STOP_ALL' for row in commands)
    busy_symbols = {row['symbol'] for row in commands if row['symbol']}
    result: dict[str, dict] = {}
    for target in targets:
        busy = stop_all or target['symbol'] in busy_symbols
        reason = run_reason or target_refusal(target)
        if not reason and busy:
            reason = PENDING_TEXT
        downside = run_reason or downside_target_refusal(target)
        if not downside and busy:
            downside = PENDING_TEXT
        streak = run_reason or buy_streak_target_refusal(target)
        if not streak and busy:
            streak = PENDING_TEXT
        automation = run_reason or automation_target_refusal(target)
        if not automation and busy:
            automation = PENDING_TEXT
        result[target['symbol']] = {'auto_margin_save_available': reason is None,
                                    'auto_margin_save_reason': reason,
                                    'downside_save_available': downside is None,
                                    'downside_save_reason': downside,
                                    'buy_streak_save_available': streak is None,
                                    'buy_streak_save_reason': streak,
                                    'automation_save_available': automation is None,
                                    'automation_save_reason': automation}
    return result


# Backward-compatible name ( callers/tests). Same function: the returned rows now additionally
# carry the downside facts; the auto-margin facts are unchanged.
demo_auto_margin_availability = demo_setting_availability


def is_demo_run(connection, run_id: Any) -> bool:
    """Read-only, lock-free: a run's trading mode is immutable after creation."""
    row = connection.execute('SELECT trading_mode FROM grid_runs WHERE id=%s', (str(run_id),)).fetchone()
    return bool(row) and row['trading_mode'] == 'DEMO'


def competing_command(connection, run_id: Any, symbol: str) -> dict | None:
    """A PENDING/PROCESSING command of this run for this coin, or a STOP_ALL of this run."""
    return connection.execute("""SELECT id, command, status FROM grid_commands
        WHERE run_id=%s AND status IN ('PENDING','PROCESSING')
          AND (symbol=%s OR command='STOP_ALL')
        ORDER BY id LIMIT 1""", (str(run_id), symbol)).fetchone()


def _admit_demo_setting(connection, *, user_id: str, account_id: str | None, run_id: Any, symbol: str,
                        target_check) -> None:
    """Shared locked admission of one explicit Demo per-coin setting save (no write).

    Same statements and lock order as owned Demo run row FOR UPDATE (user + selected Demo
    account + Demo run), then the target coin row FOR UPDATE, then the competing-command check.
    Raises DemoSettingRefused with the first failing predicate. No advisory lock is taken."""
    if not account_id:
        raise DemoSettingRefused(OWNERSHIP_TEXT)
    run = connection.execute("""SELECT r.status, r.stop_requested FROM grid_runs r
        JOIN exchange_connections a ON a.id=r.exchange_connection_id AND a.user_id=r.user_id
        WHERE r.id=%s AND r.user_id=%s AND r.exchange_connection_id=%s
          AND r.trading_mode='DEMO' AND a.trading_mode='DEMO'
        FOR UPDATE OF r""", (str(run_id), str(user_id), str(account_id))).fetchone()
    refusal = run_refusal(run)
    if refusal:
        raise DemoSettingRefused(refusal)
    target = connection.execute("""SELECT status FROM grid_run_symbols
        WHERE run_id=%s AND symbol=%s FOR UPDATE""", (str(run_id), symbol)).fetchone()
    refusal = target_check(target)
    if refusal:
        raise DemoSettingRefused(refusal)
    if competing_command(connection, run_id, symbol):
        raise DemoSettingRefused(PENDING_TEXT)


def admit_demo_buy_streak_setting(connection, *, user_id: str, account_id: str | None, run_id: Any,
                                  symbol: str) -> None:
    """shared locked admission of one explicit Demo BUY-streak limit save (no write).

    Same `_admit_demo_setting` statements and run -> coin lock order as the auto-margin/downside saves, with
    the existing RUNNING-only target rule. The caller (`grid_buy_streak.save_policy`) runs it on its OWN open
    transaction after its existing run advisory lock and BEFORE any setting/state/event write; its existing
    generation/revision check, UPDATE and CONFIG event remain the single write path. No advisory lock here."""
    _admit_demo_setting(connection, user_id=user_id, account_id=account_id, run_id=run_id,
                        symbol=symbol, target_check=buy_streak_target_refusal)


def admit_demo_automation_setting(connection, *, user_id: str, account_id: str | None, run_id: Any,
                                  symbol: str) -> None:
    """shared locked admission of one explicit Demo automation-controls save (no write).

    Same `_admit_demo_setting` statements and run -> coin lock order as the other Demo per-coin settings, with
    the existing RUNNING-only target rule and the existing stale text of the automation save. The caller
    (`grid_automation.update_controls`) runs it on its OWN open transaction after its existing run advisory lock
    and BEFORE any other query or write; its existing SOURCE_PAIRS/pencil guards, generation/revision CAS,
    UPDATE, shift-state reset, manual-pin release and journal INSERT remain the single write path."""
    _admit_demo_setting(connection, user_id=user_id, account_id=account_id, run_id=run_id,
                        symbol=symbol, target_check=automation_target_refusal)


def save_demo_downside_policy(connection, *, user_id: str, account_id: str | None, run_id: Any, symbol: str,
                              enabled: bool, profit_buffer_pct: Any, generation: Any, revision: int) -> dict:
    """atomically admit and apply one explicit Demo downside-protection save.

    Must run inside a single transaction (`database.connect()`); raises DemoSettingRefused before any
    write. Admission is the shared `_admit_demo_setting` (same run -> coin row locks as the auto-margin
    save and the Demo command admissions) with the existing RUNNING-only target rule. The applied UPDATE
    is the unchanged legacy statement of the downside route (same enabled/buffer values, revision + 1,
    state reset, generation + revision CAS); no amount, threshold or buffer is computed or changed here."""
    _admit_demo_setting(connection, user_id=user_id, account_id=account_id, run_id=run_id,
                        symbol=symbol, target_check=downside_target_refusal)
    row = connection.execute("""UPDATE grid_run_symbols SET downside_protection_enabled=%s,
        downside_profit_buffer_pct=%s, downside_protection_revision=downside_protection_revision+1,
        downside_protection_state=NULL, updated_at=now()
        WHERE run_id=%s AND symbol=%s AND status='RUNNING'
          AND cycle_generation=%s AND downside_protection_revision=%s
        RETURNING symbol,downside_protection_revision""",
        (enabled, profit_buffer_pct, str(run_id), symbol, generation, revision)).fetchone()
    if not row:
        raise DemoSettingRefused(DOWNSIDE_STALE_TEXT)
    return row


def save_demo_auto_margin_policy(connection, *, user_id: str, account_id: str | None, run_id: Any,
                                 symbol: str, enabled: bool, generation: Any, revision: int) -> dict:
    """Atomically admit and apply one explicit Demo auto-margin ON/OFF save.

    Must run inside a single transaction (`database.connect()`); raises DemoSettingRefused
    before any write. The applied UPDATE is the unchanged legacy statement (same retained
    generation pinning, revision increment and observation reset)."""
    _admit_demo_setting(connection, user_id=user_id, account_id=account_id, run_id=run_id,
                        symbol=symbol, target_check=target_refusal)
    row = connection.execute("""UPDATE grid_run_symbols SET auto_margin_enabled=%s,
        auto_margin_retained_generation=CASE WHEN status='POSITION_ONLY' THEN cycle_generation ELSE NULL END,
        auto_margin_revision=auto_margin_revision+1, auto_margin_observation=NULL, updated_at=now()
        WHERE run_id=%s AND symbol=%s AND status IN ('RUNNING','POSITION_ONLY')
          AND cycle_generation=%s AND auto_margin_revision=%s
        RETURNING symbol,auto_margin_enabled,auto_margin_revision""",
        (enabled, str(run_id), symbol, generation, revision)).fetchone()
    if not row:
        raise DemoSettingRefused(STALE_TEXT)
    return row
