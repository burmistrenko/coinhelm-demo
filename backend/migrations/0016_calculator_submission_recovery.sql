UPDATE calculator_orders
SET status = 'ENTRY_CANCELLED',
    completed_at = COALESCE(completed_at, updated_at),
    updated_at = now()
WHERE status = 'NEEDS_ATTENTION'
  AND exchange_order_id IS NULL
  AND error_text LIKE 'Bybit rejected the order request:%';
