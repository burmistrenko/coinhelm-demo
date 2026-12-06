import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useState } from 'react';
import { Alert, Box, Button, Typography } from '@mui/material';
import { GridCoinDialog, GridCoinSettingsButton } from '../../grid/components/GridCoinSettings';
import { GridCreationProtectionFields } from '../../grid/components/GridCreationForm';
import { gridProtectionChangeSet } from '../../grid/gridPositionControl';
import { protectionPercentDraft, protectionPercentChanges, protectionTakeProfitEstimate, protectionRoundedUnchanged } from '../calculatorProtectionPercent';

export default function CalculatorProtectionEditor({ api, position, disabled, onChanged }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState({});
  const [baseline, setBaseline] = useState({});
  const [submitting, setSubmitting] = useState(false);
  const [commands, setCommands] = useState([]);
  const [message, setMessage] = useState(null);
  const [initial, setInitial] = useState({});
  const projected = protectionPercentChanges(baseline, draft, initial);
  const tpEstimate = protectionTakeProfitEstimate(baseline, projected.prices.takeProfit);
  const money = value => `${new Intl.NumberFormat('en-US', { maximumFractionDigits: 3, minimumFractionDigits: 2, signDisplay: 'auto' }).format(value)} USDT`;
  const price = value => value == null || value === '' ? '—' : new Intl.NumberFormat('en-US', { maximumFractionDigits: 12 }).format(Number(value));
  const busy = submitting || commands.length > 0;
  const changeSet = gridProtectionChangeSet({
    ...projected.prices, currentTakeProfit: baseline.takeProfit, currentStopLoss: baseline.stopLoss || '0',
  });
  const { changes } = changeSet;
  const error = projected.error || changeSet.error;
  const unchanged = protectionRoundedUnchanged(baseline, draft, initial, projected.prices);
  const noPriceChanges = !Object.keys(changes).length;
  const roundingText = unchanged.map(field => {
    const name = field === 'takeProfit' ? 'TP' : 'SL';
    const target = Number(projected.prices[field]);
    const tick = Number(baseline.tickSize);
    const sign = (baseline.direction === 'LONG') === (field === 'takeProfit') ? 1 : -1;
    const raw = Number(baseline.averagePrice) * (1 + sign * Number(draft[field]) / 100);
    return `${name}: ${price(raw)} → ${price(target)} USDT after rounding. Exchange tick size: ${price(tick)} USDT. Adjacent levels: ${[target - tick, target + tick].filter(value => value > 0).map(price).join(' and ')} USDT.`;
  }).join(' ');

  const start = () => {
    const percent = protectionPercentDraft(position);
    setBaseline(position);
    setInitial(percent); setDraft(percent); setMessage(null);
    setOpen(true);
  };
  const save = async () => {
    if (disabled || busy || error || !Object.keys(changes).length) return;
    setSubmitting(true);
    setMessage(null);
    try {
      const result = await api.updateCalculatorProtection({ orderId: position.orderId, ...changes });
      setCommands(result.commandIds);
      setMessage({ severity: 'info', text: 'Reconciling the changes with the exchange.' });
    } catch (requestError) {
      setMessage({ severity: 'error', text: requestError.message });
    } finally {
      setSubmitting(false);
    }
  };

  useEffect(() => {
    if (!commands.length) return undefined;
    let active = true;
    let timer;
    const poll = async () => {
      try {
        const results = await Promise.all(commands.map(id => api.getCalculatorCommand(id)));
        if (!active) return;
        if (results.every(result => ['DONE', 'ERROR'].includes(result.status))) {
          const failures = results.filter(result => result.status === 'ERROR');
          const fresh = await api.getCalculatorCloseQuote(position.symbol).catch(() => null);
          if (!active) return;
          if (fresh?.orderId === position.orderId) {
            onChanged(fresh);
            const percent = protectionPercentDraft(fresh);
            setBaseline(fresh); setInitial(percent); setDraft(percent);
          }
          setMessage(failures.length ? {
            severity: 'error',
            text: [failures.length < results.length ? 'Only some of the changes have been confirmed.' : '',
              ...failures.map(result => result.error || 'The exchange did not confirm the change.')].filter(Boolean).join(' '),
          } : { severity: 'success', text: 'The exchange confirmed the change in TP/SL.' });
          setCommands([]);
          return;
        }
        setMessage({ severity: 'info', text: 'Reconciling the changes with the exchange.' });
      } catch (requestError) {
        if (active) setMessage({ severity: 'warning', text: requestError.message });
      }
      if (active) timer = window.setTimeout(poll, 1200);
    };
    void poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [api, commands, onChanged, position.orderId, position.symbol]);

  const field = key => ({
    unit: '% from the average entry price', value: draft[key], disabled: disabled || busy,
    onValue: value => setDraft(old => ({ ...old, [key]: value })),
  });
  return <>
    <GridCoinSettingsButton section="PROTECTION" symbol={position.symbol} edit onClick={start} disabled={disabled} />
    <GridCoinDialog section="PROTECTION" symbol={position.symbol} open={open} onClose={() => setOpen(false)}>
      <Typography variant="body2">{position.direction} · Average entry price: <b>{price(baseline.averagePrice)} USDT</b> · Current price (Mark): <b>{price(position.markPrice)} USDT</b></Typography>
      <Typography variant="caption" color="text.secondary">Price at {new Date(Number(position.observedAtMs)).toLocaleString('en-US')}. Percentages measure price movement from the average entry price, without multiplying by leverage.</Typography>
      <GridCreationProtectionFields
        takeProfit={{ ...field('takeProfit'), helperText: `TP Price: ${price(projected.prices.takeProfit)} USDT` }}
        stopLoss={{ ...field('stopLoss'), helperText: Number(projected.prices.stopLoss) === 0 ? 'No Stop Loss. 0 — remove protection.' : `SL price: ${price(projected.prices.stopLoss)} USDT` }} />
      <Typography variant="caption" color="text.secondary">At startup: TP {price(position.originalTakeProfitPct)}% · SL {position.originalStopLossPct == null ? '—' : Number(position.originalStopLossPct) === 0 ? 'disabled' : `${price(position.originalStopLossPct)}%`}. Levels are rounded to the exchange tick size.</Typography>
      <Box sx={{ p: 2, border: '1px solid', borderColor: 'divider', borderRadius: 2 }}>
        <Typography fontWeight={700}>Result with new TP</Typography>
        {tpEstimate ? <>
          <Typography variant="body2">Before fees: {money(tpEstimate.gross)}</Typography>
          <Typography variant="body2">Entry fee · estimate {baseline.entryFeeRole || 'at the fee rate'}: {money(tpEstimate.entryFee)}</Typography>
          <Typography variant="body2">Exit fee · maker estimate: {money(tpEstimate.exitFee)}</Typography>
          <Typography fontWeight={700} color={tpEstimate.net >= 0 ? 'success.main' : 'error.main'}>Total after fees: {money(tpEstimate.net)}</Typography>
          <Typography variant="caption" color="text.secondary">For the full quantity {price(baseline.quantity)} if filled at the TP price. Excludes funding. Fees are estimates; source: {baseline.feeSource}. TP - PostOnly, execution not guaranteed.</Typography>
        </> : <Typography variant="body2" color="text.secondary">There is no confirmed data for calculation. Check the TP percentage and update the position data.</Typography>}
      </Box>
      <Typography variant="body2" color="text.secondary">TP changes the price of an existing PostOnly order. SL sets the price for triggering exchange protection.</Typography>
      {message ? <EventNotice severity={message.severity}>{message.text}</EventNotice> : null}
      {!projected.error && unchanged.length > 0 && !busy ? <Alert severity="info">The percentage has been changed, but the price after rounding is the same as the current price. {roundingText}{noPriceChanges ? ' There is nothing to save - select the percentage at which the price will change.' : ''}</Alert> : null}
      {error && !busy && (projected.error || !noPriceChanges) ? <EventNotice severity="warning">{error}</EventNotice> : null}
      {!error || busy || !noPriceChanges || projected.error || unchanged.length ? null : <Typography variant="caption" color="text.secondary">Change TP or SL. The save will become available when the exchange level price changes.</Typography>}
      <Box><Button variant="contained" disabled={disabled || busy || Boolean(error) || !Object.keys(changes).length} onClick={save}>
        {busy ? 'Reconciling with the exchange…' : 'Save TP/SL'}
      </Button></Box>
    </GridCoinDialog>
  </>;
}
