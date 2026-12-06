import { Alert, Box, Chip, Tooltip, Typography } from '@mui/material';
import { sortGridOrdersByPriceAscending, gridPartialPart, GRID_PARTIAL_RULE_TEXT, GRID_OPENING_FREEZE_ROW_TEXT, gridOpeningFreezeText, gridOpeningFreezeMarginText } from '../gridOrderDisplay';

// Same partial-part marker for ordinary LONG, SHORT and Neutral rows.
// Read-only: keyboard-focusable (tabIndex 0) so the explanation is reachable by Tab;
// describeChild keeps the visible quantity/lot label as the accessible name and exposes
// the rule text as its description. Focus ring reuses the GridCoinTitle pattern.
export function GridPartialPartMarker({ order, cellQuantity, coin = '' }) {
  const part = gridPartialPart(order, cellQuantity);
  if (!part) return null;
  return <Tooltip arrow describeChild title={`${GRID_PARTIAL_RULE_TEXT} Executed on the source order when this part was created: ${part.endpoint} ${coin}.`}>
    <Chip size="small" variant="outlined" tabIndex={0}
      sx={{ mt: .25, '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2 } }}
      label={part.lot != null ? `Part of lot · ${part.quantity} of ${part.lot} ${coin}`.trim() : `Part of lot · ${part.quantity} ${coin}`.trim()} />
  </Tooltip>;
}

// Same explanation line under the order columns of every Grid type.
export function GridPartialRuleNote({ active }) {
  return active ? <Typography variant="caption" display="block" color="text.secondary" sx={{ mt: 1 }}>{GRID_PARTIAL_RULE_TEXT}</Typography> : null;
}

// Same opening-freeze note and row marker for ordinary LONG, SHORT and Neutral.
export function GridOpeningFreezeNote({ state }) {
  const text = gridOpeningFreezeText(state);
  const margin = gridOpeningFreezeMarginText(state);
  return text ? <Alert severity="warning" sx={{ mt: 1.5 }} role="status">{text}{margin ? <><br />{margin}</> : null}</Alert> : null;
}

// read-only, keyboard-reachable (Tab) so Escape on the tooltip keeps focus on
// the marker; describeChild keeps the visible label as the accessible name and exposes
// the freeze explanation as its description. Focus ring reuses the GridCoinTitle pattern.
export function GridFrozenOrderMarker({ state }) {
  return <Tooltip arrow describeChild title={gridOpeningFreezeText(state) || ''}>
    <Chip size="small" color="warning" variant="outlined" tabIndex={0}
      sx={{ mt: .25, '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2 } }}
      label={GRID_OPENING_FREEZE_ROW_TEXT} />
  </Tooltip>;
}

export function GridOrderRow({ price, distance, quantity, highlighted, paired, positionDistance, children }) {
  return <Box sx={{
    px: 1.25, py: .7, display: 'grid', alignItems: 'center', gap: 1,
    gridTemplateColumns: paired ? 'minmax(135px,1fr) auto minmax(32px,.4fr)' : 'minmax(0,1fr) auto minmax(0,1fr)',
    borderBottom: '1px solid', borderColor: highlighted ? 'info.main' : 'divider',
    bgcolor: highlighted ? 'action.hover' : 'transparent',
  }}>
    <Box>{price}{children}</Box>
    {/* read-only, keyboard-reachable (Tab) explanation; same focus ring as GridCoinTitle. */}
    <Tooltip title="Price movement required to reach the order price" arrow describeChild>
      <Typography variant="body2" color="text.secondary" tabIndex={0}
        sx={{ whiteSpace: 'nowrap', '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2 } }}>{distance}</Typography>
    </Tooltip>
    {quantity}
  </Box>;
}

export default function GridOrderColumns({ orders, renderOrder, sideLabels = {}, separateWaiting = false, confirmedOrderIds }) {
  return <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, gap: 1.5, mt: 1.5 }}>
    {[['Buy', 'BUY · build position', '#ff9e64'], ['Sell', 'SELL · realize PnL', 'success.main']].map(([side, label, color]) => {
      const rows = sortGridOrdersByPriceAscending(orders.filter(row => row.side === side));
      // waiting orders stay in their price place (BUY: farthest on top, SELL: farthest at the bottom),
      // so a bought BUY visually flows into its SELL; they are only marked, not moved to a separate group.
      const waiting = rows.filter(row => row.status === 'WAITING').length;
      const confirmed = Array.isArray(confirmedOrderIds) ? rows.filter(row => confirmedOrderIds.includes(String(row.exchange_order_id))).length : null;
      return <Box key={side} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1.5, overflow: 'hidden' }}>
        <Box sx={{ px: 1.25, py: .75, borderBottom: '1px solid', borderColor: 'divider', display: 'flex' }}>
          <Typography variant="caption" color={color} fontWeight={900}>{sideLabels[side] || label}</Typography><Box flexGrow={1} /><Typography variant="caption">{confirmed != null && confirmed < rows.length ? `${confirmed} on the exchange · ${rows.length-confirmed} ${waiting===rows.length-confirmed ? 'waiting' : 'reconciling'}` : separateWaiting && waiting ? `${rows.length - waiting} on exchange/reconciliation · ${waiting} pending` : `${rows.length} orders`}</Typography>
        </Box>
        {rows.length ? rows.map(row => renderOrder(row, side, color)) : <Typography color="text.secondary" textAlign="center" sx={{ py: 2 }}>No active orders</Typography>}
      </Box>;
    })}
  </Box>;
}
