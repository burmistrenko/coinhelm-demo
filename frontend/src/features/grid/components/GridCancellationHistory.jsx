import { Accordion, AccordionDetails, AccordionSummary, Box, Stack, Typography } from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { cancellationOutcome } from '../gridCancellationOutcome';

// Display-only: quantities keep their exact recorded digits (no Number
// arithmetic or rounding) and use the Russian decimal comma. A leading
// separator (".75" from the API) is shown as "0,75". Missing, malformed,
// non-finite or negative values render as a dash; zero is preserved.
const DASH = '—';
const QTY_PATTERN = /^(?:(\d+)(?:[.,](\d+))?|[.,](\d+))$/;
function qty(value) {
  if (typeof value !== 'string' && typeof value !== 'number') return DASH;
  const match = String(value).trim().match(QTY_PATTERN);
  if (!match) return DASH;
  if (match[3] !== undefined) return `0,${match[3]}`;
  return match[2] !== undefined ? `${match[1]},${match[2]}` : match[1];
}

function when(value) {
  if (value === null || value === undefined || value === '') return DASH;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? DASH : date.toLocaleString('en-US');
}

function Entry({ row }) {
  const outcome = cancellationOutcome(row);
  const proof = row.proof || {};
  const isBuy = row.side === 'Buy';
  const selected = { TP: 'overall TP', SELL: 'another SELL cell', MARKET: 'market sell' }[proof.destination?.kind];
  const destination = isBuy ? 'not applicable to BUY' : (selected || DASH);
  return <Box sx={{ p: 1.5, border: '1px solid', borderColor: 'divider', borderRadius: 1 }}>
    <Typography variant="body2" fontWeight={700} color={`${outcome.severity}.main`}>{outcome.label} · {isBuy ? 'BUY' : 'SELL'}</Typography>
    <Typography variant="caption" display="block">{when(row.createdAt)}</Typography>
    <Typography variant="caption" display="block" color="text.secondary">Original order data recorded in the cancellation log (not the current exchange state):</Typography>
    <Typography variant="body2">Original quantity: {qty(row.quantity)}</Typography>
    <Typography variant="body2">Executed on original order: {qty(proof.executedQuantity)}</Typography>
    <Typography variant="body2">Original order remainder: {qty(proof.remainingQuantity)}</Typography>
    <Typography variant="body2">Remainder destination: {destination}</Typography>
    <Typography variant="body2">{row.message}</Typography>
    {!isBuy && proof.destination?.kind === 'MARKET' && proof.routePhase === 'CONFIRMED' && <>
      <Typography variant="body2">Sold at market: {qty(proof.destinationExecutedQuantity)}</Typography>
      <Typography variant="body2">Remainder after sale: {qty(proof.destinationRemainingQuantity)}</Typography>
    </>}
  </Box>;
}

export default function GridCancellationHistory({ rows = [], extraBuyMarginAdded, extraBuyLatest }) {
  const hasExtraBuy = Number(extraBuyMarginAdded) > 0 || Boolean(extraBuyLatest);
  if (!rows.length && !hasExtraBuy) return null;
  // Historical outcomes belong only in the collapsed journal. Loading or
  // polling this snapshot must never replay old outcomes as notifications.
  return <Accordion disableGutters elevation={0} sx={{ my: 1 }} slotProps={{ transition: { unmountOnExit: true } }}>
    <AccordionSummary expandIcon={<ExpandMoreIcon />}><Typography variant="body2">Transaction history · {rows.length + Number(hasExtraBuy)}</Typography></AccordionSummary>
    <AccordionDetails><Stack spacing={1}>
      {hasExtraBuy && <Box sx={{ p: 1.5, border: '1px solid', borderColor: 'divider', borderRadius: 1 }}>
        <Typography variant="body2" fontWeight={700}>Extra BUY</Typography>
        {Number(extraBuyMarginAdded) > 0 && <Typography variant="body2">Confirmed margin top-up: {Number(extraBuyMarginAdded).toLocaleString('en-US', { maximumFractionDigits: 2 })} USDT.</Typography>}
        {extraBuyLatest?.message && <Typography variant="body2">{extraBuyLatest.message}</Typography>}
      </Box>}
      {rows.map(row => <Entry key={row.cancelId} row={row} />)}
    </Stack></AccordionDetails>
  </Accordion>;
}
