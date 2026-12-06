import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useMemo, useState } from 'react';
import { Alert, Autocomplete, Box, Button, Checkbox, Chip, FormControl, InputLabel, MenuItem, Select, Stack, TextField, Typography } from '@mui/material';
import { api } from '../../../api/client';
import { mergeMarginItems } from '../binanceMarginDisplay';

export default function BinanceMarginSettings({ accountId, onBusyChange, disabled = false }) {
  const [symbols, setSymbols] = useState([]);
  const [options, setOptions] = useState([]);
  const [mode, setMode] = useState('');
  const [items, setItems] = useState([]);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  useEffect(() => { onBusyChange?.(busy); }, [busy, onBusyChange]);
  useEffect(() => {
    let cancelled = false;
    api.getBinanceMargin(accountId).then((data) => {
      if (cancelled) return;
      setItems(data.items || []);
      setOptions(data.options || []);
      setSymbols(data.selectedSymbols || []);
    }).catch((err) => { if (!cancelled) setError(err.message); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [accountId]);
  const known = useMemo(() => new Map(items.map((item) => [item.symbol, item])), [items]);
  const isolated = items.filter((item) => item.marginMode === 'ISOLATED_MARGIN');
  const selectedItems = symbols.map((symbol) => known.get(symbol) || { symbol, marginMode: null });
  const choices = useMemo(() => [...new Set([...options, ...symbols])].sort(), [options, symbols]);
  const run = async (apply) => {
    setBusy(true); setError(''); setNotice('');
    try {
      const data = apply ? await api.setBinanceMargin(accountId, symbols) : await api.getBinanceMargin(accountId, symbols);
      setItems((current) => mergeMarginItems(current, data.items || []));
      if (apply) {
        const complete = data.items?.length && data.items.every((item) => ['CHANGED', 'ALREADY_SET'].includes(item.status));
        setNotice(complete ? 'Binance has confirmed Isolated for selected coins.' : 'The margin mode was not applied to every coin. Results for each coin are shown below.');
      }
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };
  return <Box sx={{ mt: 2, p: 2, border: '1px solid', borderColor: 'divider', borderRadius: 2 }}>
    <Typography variant="subtitle1" fontWeight={700}>Binance margin mode</Typography>
    <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>Select several coins from the list and apply Isolated to all selected ones.</Typography>
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
      <FormControl sx={{ minWidth: 180 }}><InputLabel>Margin</InputLabel><Select value={mode} label="Margin" disabled={disabled || busy || loading} onChange={(event) => setMode(event.target.value)}>
        <MenuItem value="">Keep unchanged</MenuItem><MenuItem value="ISOLATED_MARGIN">Isolated</MenuItem>
      </Select></FormControl>
      <Autocomplete multiple disableCloseOnSelect options={choices} value={symbols} loading={loading} disabled={disabled || busy || loading}
        onChange={(_, value) => { setSymbols(value); setNotice(''); }}
        getOptionDisabled={(symbol) => !symbols.includes(symbol) && symbols.length >= 50}
        renderOption={(props, symbol, state) => { const { key, ...rest } = props; return <li key={key || symbol} {...rest}><Checkbox checked={state.selected} sx={{ mr: 1 }} />{symbol}{known.get(symbol)?.marginMode === 'ISOLATED_MARGIN' ? <Chip size="small" label="Isolated" color="success" sx={{ ml: 1 }} /> : null}</li>; }}
        renderInput={(params) => <TextField {...params} label="Coins" placeholder="Search and select coins" helperText={`${symbols.length} selected · can be applied to 50 coins at a time`} />}
        sx={{ flex: 1, minWidth: 0 }} />
    </Stack>
    <Stack direction="row" spacing={1} sx={{ mt: 1 }}>
      <Button variant="contained" disabled={disabled || busy || loading || mode !== 'ISOLATED_MARGIN' || !symbols.length} onClick={() => run(true)}>{busy ? 'Checking…' : `Apply Isolated (${symbols.length})`}</Button>
      <Button disabled={disabled || busy || loading || !symbols.length} onClick={() => run(false)}>Check selected</Button>
    </Stack>
    {notice ? <EventNotice severity={selectedItems.every((item) => !item.error) ? 'success' : 'warning'} sx={{ mt: 1 }}>{notice}</EventNotice> : null}
    {error ? <EventNotice severity="error" sx={{ mt: 1 }}>{error}</EventNotice> : null}
    <Typography variant="subtitle2" sx={{ mt: 2 }}>Isolated already configured ({isolated.length})</Typography>
    <Stack direction="row" flexWrap="wrap" gap={1} sx={{ mt: 1 }}>
      {isolated.map((item) => <Chip key={item.symbol} size="small" color="success" variant="outlined" label={item.symbol} />)}
      {!isolated.length ? <Typography variant="body2" color="text.secondary">{loading ? 'Loading Binance modes...' : 'There are no confirmed coins yet.'}</Typography> : null}
    </Stack>
    {selectedItems.length ? <Typography variant="subtitle2" sx={{ mt: 2 }}>Selected coins</Typography> : null}
    {selectedItems.map((item) => <Stack key={item.symbol} direction="row" spacing={1} alignItems="center" flexWrap="wrap" sx={{ mt: 1 }}>
      <Typography variant="body2">{item.symbol}</Typography><Chip size="small" color={item.marginMode === 'ISOLATED_MARGIN' ? 'success' : 'default'} label={item.marginMode === 'ISOLATED_MARGIN' ? 'Isolated' : item.marginMode === 'REGULAR_MARGIN' ? 'Cross' : 'Unconfirmed'} />
      {item.error ? <Typography variant="body2" color="warning.main">{item.error}</Typography> : null}
    </Stack>)}
    <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>Applied separately from saving keys. Changes are blocked while the account has active trading or the selected coin has positions/orders. The “Already configured” list is fetched from Binance when opened.</Typography>
  </Box>;
}
