import { useEffect, useState } from 'react';
import { Box, Button, Stack, TextField, Typography } from '@mui/material';
import { useAccount } from '../../../app/AccountContext';

export default function ExchangeFeeFields({ symbols = [] }) {
  const { api, accountId, account } = useAccount();
  const coins = [...new Set(symbols.filter(Boolean))].sort();
  const key = JSON.stringify([accountId, coins]);
  const [state, setState] = useState(null);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let alive = true;
    setState(null);
    if (!accountId || !coins.length) return () => { alive = false; };
    Promise.all(coins.map(async symbol => {
      try {
        const result = await api.getExchangeFees(symbol);
        if (result.accountId !== accountId || result.exchange !== account?.exchange || result.tradingMode !== account?.tradingMode) {
          throw new Error('Fee rates belong to a different account.');
        }
        return { symbol, fee: result.fee };
      } catch (error) { return { symbol, error: error.message }; }
    })).then(rows => { if (alive) setState({ key, rows }); });
    return () => { alive = false; };
  }, [api, key, account?.exchange, account?.tradingMode, revision]);
  if (!coins.length) return null;
  const current = state?.key === key ? state.rows : null;
  return <Stack spacing={1} aria-label="Confirmed fee rates">
    {(current || coins.map(symbol => ({ symbol }))).map(({ symbol, fee, error }) => <Box key={symbol}>
      <Typography variant="caption">{symbol} · {fee ? fee.source === 'NATIVE' ? 'Exchange fee rates' : 'From actual fills · highest observed rates' : error || 'Checking fee rates…'}</Typography>
      <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 2, mt: 1 }}>
        {['maker', 'taker'].map(role => <TextField key={role} fullWidth size="small" label={`${role === 'maker' ? 'Maker' : 'Taker'}, %`}
          value={fee?.[`${role}FeeRate`] != null ? String(Number(fee[`${role}FeeRate`]) * 100) : ''}
          slotProps={{ input: { readOnly: true } }} helperText={fee ? 'Confirmed data · read-only' : 'Calculation is blocked without confirmed rates'} />)}
      </Box>
      {fee?.sourceSymbol && fee.sourceSymbol !== symbol ? <Typography variant="caption">History source: {fee.sourceSymbol}</Typography> : null}
    </Box>)}
    <Button size="small" onClick={() => setRevision(v => v + 1)}>Refresh fee rates</Button>
  </Stack>;
}
