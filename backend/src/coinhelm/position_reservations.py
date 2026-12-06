"""Current journaled manual-close reservations shared by position supervisors."""
from decimal import Decimal

ACTIVE = ('PREPARING', 'SUBMITTING', 'UNCERTAIN', 'OPEN', 'CANCELLING')


def reservation(database, account_id, symbol):
    with database.connect() as db:
        # Older installed schemas have no manual-close feature or journal.
        # Native foreign orders are still checked separately by each supervisor.
        if db.execute("SELECT to_regclass('position_partial_closes') AS relation").fetchone()['relation'] is None:
            return Decimal(0)
        row=db.execute("""SELECT COALESCE(sum(quantity-executed_quantity),0) AS quantity
            FROM position_partial_closes WHERE exchange_connection_id=%s AND symbol=%s
            AND status=ANY(%s)""",(account_id,symbol,list(ACTIVE))).fetchone()
    quantity=Decimal(str(row['quantity']))
    if not quantity.is_finite() or quantity<0:
        raise ValueError('The partial closure reserve has not been confirmed.')
    return quantity
