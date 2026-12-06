"""Account-scoped Calculator lifecycle list; read-only, no exchange calls."""
from fastapi import APIRouter, HTTPException, Request
from .auth import CurrentUser

router = APIRouter()


@router.get('/calculator/active-orders')
def calculator_active_orders(request: Request, user: CurrentUser) -> dict:
    from .api import _scoped_profiles
    account = _scoped_profiles(request).selected_exchange_connection(str(user['id']), 'CALCULATOR')
    if not account:
        raise HTTPException(status_code=404, detail='Trading account not found.')
    with request.app.state.database.connect() as c:
        rows = c.execute("""SELECT id,symbol,direction,order_kind,status,filled_quantity,
                   active_entry_price,error_text,updated_at,exchange_order_id,input_payload,quote_payload
            FROM calculator_orders WHERE user_id=%s AND exchange_connection_id=%s
              AND status IN ('SUBMITTING','SUBMITTED','ENTRY_OPEN','ACTIVE','CLOSING_MANUAL','NEEDS_ATTENTION')
            ORDER BY created_at,id""", (user['id'],account['id'])).fetchall()
    return {'accountId':str(account['id']), 'items':[
        dict(orderId=str(r['id']),symbol=r['symbol'],direction=r['direction'],
             orderKind=r['order_kind'],status=r['status'],
             filledQuantity=str(r['filled_quantity']),
             averagePrice=str(r['active_entry_price']) if r['active_entry_price'] is not None else None,
             exchangeOrderId=str(r.get('exchange_order_id') or ''),
             entryPrice=(r.get('input_payload') or {}).get('entryPrice'),
             plannedQuantity=((r.get('quote_payload') or {}).get('economics') or {}).get('quantity'),
             inputs=r.get('input_payload') or {},
             error=r['error_text'] or '',updatedAt=r['updated_at'].isoformat())
        for r in rows]}
