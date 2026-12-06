import { useEffect, useState } from 'react';
import { Box, Button, Stack, Typography } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';
import { formatPositionPrice } from '../../dashboard/dashboardDisplay';

export default function GridEntryQuote({ symbol, enabled = true }) {
  const { api, accountId, account } = useAccount();
  const coin = String(symbol || '').trim().toUpperCase();
  const scope = `${accountId}:${coin}`;
  const [snapshot, setSnapshot] = useState(null);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!enabled || !accountId || !/^[A-Z0-9]{3,30}$/.test(coin)) return undefined;
    let active = true, timer, inFlight = false;
    setSnapshot({ scope, loading: true });
    const load = async () => {
      if (!active || inFlight) return;
      if (document.visibilityState === 'hidden') return;
      inFlight = true;
      try {
        const quote = await api.getMarketQuote(coin);
        if (!active) return;
        if (quote.symbol !== coin || quote.exchange !== account?.exchange || quote.tradingMode !== account?.tradingMode) {
          throw new Error('The quote is for a different account or coin.');
        }
        setSnapshot({ scope, quote });
      } catch (error) {
        if (active) setSnapshot({ scope, error: error.message });
      } finally {
        inFlight = false;
        if (active) timer = window.setTimeout(load, 10000);
      }
    };
    const visible = () => { if (document.visibilityState === 'visible') { window.clearTimeout(timer); void load(); } };
    void load();
    document.addEventListener('visibilitychange', visible);
    return () => { active = false; window.clearTimeout(timer); document.removeEventListener('visibilitychange', visible); };
  }, [api, accountId, account?.exchange, account?.tradingMode, coin, enabled, revision]);
  if (!enabled) return null;
  const current = snapshot?.scope === scope ? snapshot : null;
  const quote = current?.quote;
  return <Box aria-label={`Current price ${coin || 'coins'}`} sx={{ px: 1.5, py: 1, border: '1px solid', borderColor: 'divider', borderRadius: 1.5 }}>
    {!coin ? <Typography variant="caption" color="text.secondary">Select a coin to see the current price.</Typography>
      : quote ? <Stack spacing={.25}>
        <Typography variant="body2" fontWeight={800}>Now {coin}: {formatPositionPrice(quote.lastPrice)} USDT</Typography>
        <Typography variant="caption" color="text.secondary">Best BUY price: {formatPositionPrice(quote.bid1Price)} · SELL: {formatPositionPrice(quote.ask1Price)} USDT</Typography>
        <Typography variant="caption" color="text.secondary">Last trade price · {quote.exchange} · verified {new Date(quote.observedAt).toLocaleTimeString('en-US')}</Typography>
      </Stack>
      : current?.error ? <Stack direction="row" alignItems="center" spacing={1}>
        <Typography variant="caption" color="warning.main">No recent quote: {current.error}</Typography>
        <Button size="small" onClick={() => setRevision(value => value + 1)}>Update price</Button>
      </Stack> : <Typography variant="caption" color="text.secondary">Loading the current price {coin}…</Typography>}
  </Box>;
}
