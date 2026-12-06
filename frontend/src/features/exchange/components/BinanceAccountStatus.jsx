import { useEffect, useState } from 'react';
import { Alert, Box, Button, Chip, Stack, Typography } from '@mui/material';
import { api } from '../../../api/client';

const rate = (value) => value == null ? '—' : `${(Number(value) * 100).toFixed(4).replace(/0+$/, '').replace(/\.$/, '')}%`;

export default function BinanceAccountStatus({ accountId, tradingMode }) {
  const [facts, setFacts] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let cancelled = false;
    setFacts(null);
    setError('');
    api.getBinancePreflight(accountId).then((data) => { if (!cancelled) setFacts(data); })
      .catch((err) => { if (!cancelled) setError(err.message); });
    return () => { cancelled = true; };
  }, [accountId]);
  const check = async () => {
    setBusy(true);
    setError('');
    try { setFacts(await api.checkBinancePreflight(accountId)); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };
  const fees = facts?.fees;
  const demo = (facts?.tradingMode || tradingMode) === 'DEMO';
  return <Box sx={{ mt: 1.5 }}>
    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
      <Typography variant="subtitle2">Binance USDⓈ-M</Typography>
      <Chip size="small" color={facts?.api === 'OK' && !facts?.error ? 'success' : 'default'} label={facts?.api === 'OK' && !facts?.error ? 'Account connection verified' : 'Connection check required'} />
      <Button size="small" disabled={busy} onClick={check}>{busy ? 'Checking…' : facts?.api === 'OK' && !facts?.error ? 'Check again' : 'Check account connection'}</Button>
    </Stack>
    {error || facts?.error ? <Alert severity="warning" sx={{ mt: 1 }}>{error || facts.error}</Alert> : null}
    {fees ? <>
      <Typography variant="body2">{facts.mode} · {facts.symbol}: {facts.marginMode === 'ISOLATED_MARGIN' ? 'Isolated' : 'Cross'}</Typography>
      <Typography variant="body2">{demo ? 'Virtual USDT' : 'USDT'}: {facts.usdtBalance} · BNB: {fees.bnbBalance ?? 'unconfirmed'}</Typography>
      <Typography variant="body2">BNB Fee Discount: {fees.feeBurn === true ? 'ON · 10%' : fees.feeBurn === false ? 'OFF' : 'unconfirmed'} · private data stream: {facts.privateStream === 'OK' ? 'available' : 'unconfirmed'}</Typography>
      <Typography variant="body2">Base maker fee {rate(fees.baseMakerFee)} / taker {rate(fees.baseTakerFee)}</Typography>
      {fees.discountEligible ? <Typography variant="body2">Expected maker fee with BNB {rate(fees.effectiveMakerFee)} / taker {rate(fees.effectiveTakerFee)}</Typography> : null}
      <Typography variant="caption" color="text.secondary">Calculation: base rate. Actual fee is determined by execution. {facts.checkedAt ? `Verified: ${new Date(facts.checkedAt).toLocaleString('en-US')}` : ''}</Typography>
      {facts.warnings?.map((warning) => <Typography key={warning} variant="body2" color="warning.main" sx={{ mt: .5 }}>{warning}</Typography>)}
    </> : <Typography variant="body2" color="text.secondary">{demo ? 'Demo check: Futures access, virtual balance, margin modes, fees and the private data stream. BNB settings are unchanged.' : 'Verification includes setting up fee payment in BNB for this account.'}</Typography>}
  </Box>;
}
