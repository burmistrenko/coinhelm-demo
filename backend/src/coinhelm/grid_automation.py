"""Owner controls for supplementary Grid mechanics, independent of normal cells."""
from psycopg.errors import LockNotAvailable
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, Field, model_validator
from .grid_demo_settings_admission import admit_demo_automation_setting, is_demo_run

CONTROLS = ('shift', 'extra_sell')

# Existing refusal texts of the automation save (unchanged wording; named for reuse).
BUSY_TEXT = 'The bot completes the current operation. Repeat the change after a few seconds.'
SOURCE_PAIRS_TEXT = 'Automation based on the average entry price is unavailable in Source pairs mode.'
PENCIL_TEXT = 'Wait for the manual price amendment to be confirmed first.'
STALE_TEXT = 'The cycle or settings have changed. Update your card.'


class AutomationBusy(ValueError):
    """the existing pre-write BUSY refusal (run advisory lock not obtained within the existing 5 s).

    Raised before ANY query/write of the save. PostgreSQL has aborted the transaction, so the caller must let the
    whole transaction roll back (nothing - not even an identity proof - is stored). Same text as before; still a
    ValueError, so every legacy caller keeps its existing 409 mapping."""


class GridAutomationRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=40)
    control: Literal['shift', 'extra_sell']
    enabled: bool = Field(strict=True)
    cycle_generation: UUID = Field(alias='cycleGeneration')
    revision: int = Field(ge=0, strict=True)
    # Demo only: optional durable original identity; both or neither (a legacy body is unchanged).
    request_id: UUID | None = Field(default=None, alias='requestId')
    run_id: UUID | None = Field(default=None, alias='runId')

    @model_validator(mode='after')
    def _paired_identity(self):
        if (self.request_id is None) != (self.run_id is None):
            raise ValueError('requestId and runId must be sent together')
        return self


def allowed(symbol, control):
    # Pre-migration fixtures retain the established policy. Persisted rows always
    # contain explicit controls; malformed values never enable an action.
    if symbol.get('sell_strategy') == 'SOURCE_PAIRS_V1' and control in ('shift', 'shift_buy', 'shift_sell'):
        return False
    controls = symbol.get('automation_controls')
    if symbol.get('sell_strategy') == 'SOURCE_PAIRS_V1':
        return control == 'extra_sell' and isinstance(controls, dict) and controls.get(control) is True
    if isinstance(controls, dict) and 'shift' in controls:
        # Legacy automatic re-entry and independent repricing are retired.
        if control not in CONTROLS:
            return False
        return controls.get(control) is True
    return controls is None or (isinstance(controls, dict) and controls.get(control) is True)


def supplementary_entry_allowed(symbol):
    # This is the background SELL-reseed operation, including its own
    # preparatory acquisition. It is independent of repeat-BUY automation
    # and of every explicit manual extra-BUY/price-edit operation.
    return allowed(symbol, 'extra_sell')


RUN_ACCOUNT = object()  # sentinel: direct callers default to the run's own account (DB-derived).


def _admit_demo(c, run, user_id, account_id, symbol):
    """Demo runs only: the shared owned-Demo run -> coin admission on THIS transaction.

    The run's trading mode comes from the database (immutable), never from the client/run dict. Live/legacy
    runs skip this entirely (unchanged behavior). Raises DemoSettingRefused (a ValueError) before any write."""
    if not is_demo_run(c, run['id']):
        return
    if account_id is RUN_ACCOUNT:
        row = c.execute('SELECT exchange_connection_id FROM grid_runs WHERE id=%s', (str(run['id']),)).fetchone()
        account_id = str(row['exchange_connection_id']) if row and row['exchange_connection_id'] else None
    admit_demo_automation_setting(c, user_id=str(user_id), account_id=account_id, run_id=run['id'],
                                  symbol=symbol)


def update_controls_on(c, run, user_id, payload, *, account_id=RUN_ACCOUNT, refused=ValueError):
    """The single automation-controls save, on the CALLER's open transaction ( refactor; statements,
    order, texts and writes are exactly those of the former `update_controls` body).

    Order: SET LOCAL lock_timeout 5s -> existing run advisory xact lock (same key as the worker) -> lock_timeout 0
    -> Demo run/coin admission -> SOURCE_PAIRS shift guard -> in-flight pencil guard -> the same UPDATE
    (generation + revision CAS) -> shift-state reset / manual-pin release (shift only) -> one journal INSERT.

    Raises AutomationBusy (BUSY_TEXT) when the advisory lock is not obtained: the transaction is aborted and must
    roll back. The three known pre-write refusals (SOURCE_PAIRS, pencil, stale CAS) are raised as `refused(text)`
    (default ValueError = unchanged legacy behaviour; the identified path passes DemoSettingRefused so
    they become durable REFUSED proofs). Nothing after the first write raises a refusal deliberately."""
    symbol = payload.symbol.strip().upper()
    # Queue behind the current monitor pass rather than racing its next pass.
    try:
        c.execute("SET LOCAL lock_timeout='5s'")
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', (str(run['id']),))
    except LockNotAvailable as exc:
        raise AutomationBusy(BUSY_TEXT) from exc
    c.execute("SET LOCAL lock_timeout='0'")
    # Demo run/coin admission after the advisory lock and before every existing query/write.
    _admit_demo(c, run, user_id, account_id, symbol)
    if payload.control == 'shift' and payload.enabled and c.execute("SELECT 1 FROM grid_run_symbols WHERE run_id=%s AND symbol=%s AND sell_strategy='SOURCE_PAIRS_V1'", (run['id'],symbol)).fetchone():
        raise refused(SOURCE_PAIRS_TEXT)
    if payload.control=='shift' and payload.enabled:
        if c.execute("SELECT 1 FROM grid_order_price_edits WHERE run_id=%s AND symbol=%s AND status IN ('SUBMITTING','ACCEPTED','UNCERTAIN') LIMIT 1",(run['id'],symbol)).fetchone():
            raise refused(PENCIL_TEXT)
    row = c.execute('''UPDATE grid_run_symbols SET
        automation_controls=jsonb_set(automation_controls,ARRAY[%s],to_jsonb(%s::boolean)),
        automation_revision=automation_revision+1,updated_at=now()
        WHERE run_id=%s AND symbol=%s AND status='RUNNING'
          AND cycle_generation=%s AND automation_revision=%s
        RETURNING automation_controls,automation_revision''',
        (payload.control,payload.enabled,run['id'],symbol,
         payload.cycle_generation,payload.revision)).fetchone()
    if not row:
        # The CAS matched no row: nothing was written.
        raise refused(STALE_TEXT)
    if payload.control=='shift':
        c.execute('UPDATE grid_run_symbols SET grid_shift_state=NULL WHERE run_id=%s AND symbol=%s',
            (run['id'],symbol))
        if payload.enabled:
            c.execute("""UPDATE grid_orders o SET manual_price=false WHERE run_id=%s AND symbol=%s
                AND role IN ('CELL_BUY','CELL_SELL') AND cycle_number=(SELECT cycle_number FROM grid_run_symbols WHERE run_id=%s AND symbol=%s)
                AND NOT EXISTS(SELECT 1 FROM grid_lifebuoys l WHERE l.batch_id=o.extra_buy_batch_id)""",
                (run['id'],symbol,run['id'],symbol))
    c.execute('''INSERT INTO grid_automation_changes
        (run_id,symbol,cycle_generation,user_id,control,enabled,revision)
        VALUES (%s,%s,%s,%s,%s,%s,%s)''',
        (run['id'],symbol,payload.cycle_generation,user_id,
         payload.control,payload.enabled,row['automation_revision']))
    return dict(row)


def update_controls(database, run, user_id, payload, *, account_id=RUN_ACCOUNT):
    """Legacy public helper (unchanged contract): opens its own transaction around `update_controls_on`."""
    with database.connect() as c:
        return update_controls_on(c, run, user_id, payload, account_id=account_id)
