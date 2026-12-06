import FormControlLabel from '../components/ControlLabel';
import BinanceAccountStatus from '../features/exchange/components/BinanceAccountStatus';
import BinanceMarginSettings from '../features/exchange/components/BinanceMarginSettings';
import { useCallback, useEffect, useState } from 'react';
import {
  Alert, Box, Button, Card, CardContent, Chip, Dialog, DialogContent, DialogTitle, IconButton, FormControl, Grid, InputLabel, MenuItem, Select, Stack, Switch, TextField, Typography,
} from '@mui/material';
import AddOutlinedIcon from '@mui/icons-material/AddOutlined';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import CloseOutlinedIcon from '@mui/icons-material/CloseOutlined';
import { api } from '../api/client';
import { demoState } from '../api/demoMode';
import { ACCOUNTS_CHANGED_EVENT, useAccount } from '../app/AccountContext';
import { ACCOUNT_THEMES } from '../app/themePreference';
import ConfirmationDialog from '../components/ConfirmationDialog';
import FloatingNotice from '../components/FloatingNotice';
import { connectionNeedsAttention } from '../features/exchange/exchangeCapabilities';
import { marginModeLabel } from '../features/exchange/exchangeMarginMode';

const emptyExchange = { id: '', title: '', exchange: 'BYBIT', tradingMode: 'DEMO', apiKey: '', apiSecret: '', marginMode: null };
const emptyAi = { baseUrl: '', apiKey: '', apiKeyMasked: '', modelId: '', decisionTimeoutSec: '', maxOutputTokens: '', reasoningEffort: '' };

function ExchangeAccountEditor({ account, onSaved, onCancel, onBusyChange }) {
  const [form, setForm] = useState(account ? { ...emptyExchange, ...account, apiKey: '', apiSecret: '' } : emptyExchange);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirmMarginChange, setConfirmMarginChange] = useState(false);
  const [marginBusy, setMarginBusy] = useState(false);
  useEffect(() => { onBusyChange?.(busy || marginBusy); }, [busy, marginBusy, onBusyChange]);
  const set = (key, value) => setForm((current) => ({ ...current, [key]: value, ...(key === 'exchange' ? { marginMode: null, apiKey: '', apiSecret: '' } : {}) }));
  const persist = async () => {
    setBusy(true); setNotice(null);
    try {
      const payload = {
        title: form.title, exchange: form.exchange, tradingMode: form.tradingMode,
        apiKey: form.apiKey, apiSecret: form.apiSecret,
        marginMode: account && form.exchange === 'BYBIT' ? form.marginMode : null,
      };
      const result = account
        ? await api.updateExchangeAccount(account.id, payload)
        : await api.createExchangeAccount(payload);
      onSaved(result);
    } catch (error) { setNotice({ severity: 'error', text: error.message }); }
    finally { setBusy(false); }
  };
  const save = () => {
    const marginChanged = Boolean(account && form.marginMode && form.marginMode !== account.marginMode);
    if (marginChanged) setConfirmMarginChange(true);
    else persist();
  };
  const confirmSave = () => {
    setConfirmMarginChange(false);
    persist();
  };
  return <Card variant="outlined"><CardContent>
    <Typography variant="body2" color="text.secondary" sx={{ mt: .5 }}>{form.exchange === 'BINANCE' ? 'Binance USDT-M Futures: Requires HMAC System API Key (API Key + Secret Key). CoinHelm will check access to the Futures account. Grid requires One-way Mode and Single-Asset USDT.' : 'When saving, CoinHelm will check the Unified account, access to the USDT wallet and ContractTrade: Order + Position rights.'}</Typography>
    {form.tradingMode === 'LIVE' ? <Alert severity="warning" sx={{ mt: 1.5 }}>{form.exchange === 'BINANCE' ? "For Binance Live, enable Enable Reading and Enable Futures, and disable withdrawals. If the key is IP-restricted, allow the CoinHelm server's external IP. Saving the key does not enable trading." : 'For LIVE you need a separate Read-Write key without Withdraw permission. Saving the key does not in itself enable LIVE trading.'}</Alert> : null}
    {form.exchange === 'BINANCE' && form.tradingMode === 'DEMO' ? <Alert severity="info" sx={{ mt: 1.5 }}>Demo uses Binance Demo Trading virtual funds. Create a separate HMAC system key in the demo account; Live keys are not suitable here. <a href="https://demo.binance.com/en/my/settings/api-management" target="_blank" rel="noopener noreferrer" style={{ color: 'inherit' }}>Open demo key creation</a></Alert> : null}
    <FloatingNotice notice={notice} onClose={() => setNotice(null)} />
    <Box component="fieldset" disabled={busy || marginBusy} sx={{ border: 0, p: 0, m: 0 }}><Grid container spacing={2} sx={{ mt: .5 }}>
      <Grid size={{ xs: 12, md: 3 }}><TextField fullWidth label="Account name" placeholder="For example, Main Demo" value={form.title} onChange={(event) => set('title', event.target.value)} /></Grid>
      <Grid size={{ xs: 12, md: 2 }}><FormControl fullWidth><InputLabel>Exchange</InputLabel><Select disabled={Boolean(account) || busy || marginBusy} value={form.exchange} label="Exchange" onChange={(event) => set('exchange', event.target.value)}><MenuItem value="BYBIT">Bybit</MenuItem><MenuItem value="BINANCE">Binance · USDT-M Futures</MenuItem></Select></FormControl></Grid>
      <Grid size={{ xs: 12, md: 2 }}><FormControl fullWidth><InputLabel>Mode</InputLabel><Select disabled={busy || marginBusy} value={form.tradingMode} label="Mode" onChange={(event) => set('tradingMode', event.target.value)}><MenuItem value="DEMO">{form.exchange === 'BINANCE' ? 'Demo · Binance Demo Trading' : 'Demo'}</MenuItem><MenuItem value="LIVE">Live</MenuItem></Select></FormControl></Grid>
      {account && form.exchange === 'BYBIT' ? <Grid size={{ xs: 12, md: 3 }}><FormControl fullWidth><InputLabel>Account Margin</InputLabel><Select disabled={busy || marginBusy} value={form.marginMode || ''} label="Account Margin" onChange={(event) => set('marginMode', event.target.value)}><MenuItem value="REGULAR_MARGIN">Cross</MenuItem><MenuItem value="ISOLATED_MARGIN">Isolated</MenuItem>{form.marginMode === 'PORTFOLIO_MARGIN' ? <MenuItem value="PORTFOLIO_MARGIN" disabled>Portfolio</MenuItem> : null}</Select></FormControl></Grid> : null}
      <Grid size={{ xs: 12, md: 2.5 }}><TextField fullWidth type="password" label="API key" value={form.apiKey} onChange={(event) => set('apiKey', event.target.value)} helperText={account?.apiKeyMasked ? `Current: ${account.apiKeyMasked}` : 'Required'} /></Grid>
      <Grid size={{ xs: 12, md: 2.5 }}><TextField fullWidth type="password" label="API secret" value={form.apiSecret} onChange={(event) => set('apiSecret', event.target.value)} helperText={account?.apiSecretMasked ? `Current: ${account.apiSecretMasked}` : 'Required'} /></Grid>
    </Grid></Box>
    {account && form.exchange === 'BYBIT' && form.marginMode && form.marginMode !== account.marginMode ? <Alert severity="warning" sx={{ mt: 2 }}>This is the setup for the entire Bybit Unified account. The change will only be made if there are no active CoinHelm sessions, open positions or orders.</Alert> : null}
    {account && form.exchange === 'BINANCE' && form.tradingMode === account.tradingMode ? <BinanceMarginSettings key={account.id + account.tradingMode} accountId={account.id} disabled={busy} onBusyChange={setMarginBusy} /> : null}
    {account && form.exchange === 'BINANCE' && form.tradingMode !== account.tradingMode ? <Alert severity="info" sx={{ mt: 2 }}>First save the new keys and Demo/Live mode, then configure the margin for this connection.</Alert> : null}
    <Stack direction="row" spacing={1.5} sx={{ mt: 2 }}>
      <Button variant="contained" disabled={busy || marginBusy || !form.title.trim() || (!account && (!form.apiKey || !form.apiSecret))} onClick={save}>{busy ? 'Checking access...' : 'Check and save'}</Button>
      <Button variant="text" disabled={busy || marginBusy} onClick={onCancel}>Cancel</Button>
    </Stack>
    <ConfirmationDialog
      open={confirmMarginChange}
      title="Change account margin mode"
      description={`The mode of the entire Bybit Unified account will be changed to ${marginModeLabel(form.marginMode)}.`}
      details={[
        'CoinHelm will first check for active trading, open positions and orders.',
        'The change applies to the entire Bybit account, not just one CoinHelm module.',
      ]}
      confirmLabel="Change mode"
      confirmColor="warning"
      busy={busy}
      onCancel={() => setConfirmMarginChange(false)}
      onConfirm={confirmSave}
    />
  </CardContent></Card>;
}

function ExchangeAccountsCard() {
  const { accountId: activeAccountId, selectAccount } = useAccount();
  const [accounts, setAccounts] = useState([]);
  const [editing, setEditing] = useState(null);
  const [adding, setAdding] = useState(false);
  const [editorBusy, setEditorBusy] = useState(false);
  const closeEditor = () => { if (!editorBusy) { setAdding(false); setEditing(null); } };
  const [notice, setNotice] = useState(null);
  const [marginCommand, setMarginCommand] = useState(null);
  const [liveBusyId, setLiveBusyId] = useState('');
  const [verifyingId, setVerifyingId] = useState('');
  const [themeBusyId, setThemeBusyId] = useState('');
  const [liveConfirmation, setLiveConfirmation] = useState(null);
  const load = useCallback(async () => {
    try {
      const result = await api.getExchangeAccounts();
      setAccounts(result.items || []);
      window.dispatchEvent(new Event(ACCOUNTS_CHANGED_EVENT));
    } catch (error) { setNotice({ severity: 'error', text: error.message }); }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!marginCommand) return undefined;
    let cancelled = false;
    let timer;
    const check = async () => {
      try {
        const result = await api.getExchangeAccountCommand(marginCommand.id);
        if (cancelled) return;
        if (result.status === 'DONE') {
          setMarginCommand(null);
          await load();
          setNotice({ severity: 'success', text: `Account margin mode "${marginCommand.title}" has been changed to ${marginModeLabel(result.marginMode)}.` });
          return;
        }
        if (result.status === 'ERROR') {
          setMarginCommand(null);
          await load();
          setNotice({ severity: 'error', text: result.error || 'Bybit has not confirmed the margin mode change.' });
          return;
        }
        timer = window.setTimeout(check, 800);
      } catch (error) {
        if (!cancelled) {
          setMarginCommand(null);
          setNotice({ severity: 'error', text: error.message });
        }
      }
    };
    check();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [load, marginCommand]);
  const saved = async (account) => {
    setAdding(false); setEditing(null); setEditorBusy(false);
    if (account.marginModeCommandId) {
      setMarginCommand({ id: account.marginModeCommandId, title: account.title });
      setNotice({ severity: 'info', text: `CoinHelm checks security and changes the margin mode of the account “${account.title}”...` });
    } else {
      setNotice({ severity: 'success', text: `Account “${account.title}” has been verified and saved.` });
    }
    await load();
  };
  const verifyAccount = async (account) => {
    setVerifyingId(account.id);
    setNotice(null);
    try {
      await api.verifyExchangeAccount(account.id);
      await load();
      setNotice({ severity: 'success', text: `Connection "${account.title}" is confirmed.` });
    } catch (error) {
      setNotice({ severity: 'error', text: `${account.title}. ${error.message}` });
    } finally {
      setVerifyingId('');
    }
  };
  const setLiveTrading = async (account, enabled) => {
    setLiveBusyId(account.id); setNotice(null);
    try {
      const updated = await api.setExchangeAccountLiveTrading(account.id, enabled);
      setAccounts((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      window.dispatchEvent(new Event(ACCOUNTS_CHANGED_EVENT));
      setNotice({
        severity: enabled ? 'warning' : 'success',
        text: enabled
          ? `LIVE trading for “${account.title}” is allowed.`
          : `LIVE trading is disabled for “${account.title}”. No new position exposure will be opened.`,
      });
    } catch (error) {
      setNotice({ severity: 'error', text: error.message });
      await load();
    } finally {
      setLiveBusyId('');
    }
  };
  return <Stack spacing={2}>
    <Card><CardContent>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ sm: 'center' }}>
        <Box flexGrow={1}><Typography variant="h6" fontWeight={900}>Exchange accounts</Typography><Typography variant="body2" color="text.secondary" sx={{ mt: .5 }}>Each account has its own encrypted keys and a clear name.</Typography></Box>
        <Button variant="contained" startIcon={<AddOutlinedIcon />} onClick={() => { setAdding(true); setEditing(null); }}>Add account</Button>
      </Stack>
      <FloatingNotice notice={notice} onClose={() => setNotice(null)} />
      <Grid container spacing={2} sx={{ mt: .5 }}>
        {accounts.map((account) => {
          return <Grid key={account.id} size={{ xs: 12, md: 6, lg: 4 }}><Card variant="outlined" sx={{ height: '100%' }}><CardContent>
            <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap"><Typography variant="h6" fontWeight={900}>{account.title}</Typography><Chip size="small" color={account.verificationStatus === 'ok' ? 'success' : 'warning'} label={account.verificationStatus === 'ok' ? 'Verified' : account.verificationStatus === 'key_expired' ? 'The key has expired' : connectionNeedsAttention(account) ? 'Requires reconnection' : 'Verification required'} /></Stack>
            <Typography variant="body2" color="text.secondary" sx={{ mt: .5 }}>{account.exchange} · {account.tradingMode}</Typography>
            <FormControl fullWidth size="small" sx={{ mt: 1.5 }}>
              <InputLabel id={`account-theme-${account.id}`}>Account theme</InputLabel>
              <Select labelId={`account-theme-${account.id}`} label="Account theme" value={account.theme || 'crypto-man'} disabled={Boolean(themeBusyId)} onChange={async (event) => {
                const theme = event.target.value;
                setThemeBusyId(account.id);
                try {
                  await api.setExchangeAccountTheme(account.id, theme);
                  await load();
                  setNotice({ severity: 'success', text: `The theme for account “${account.title}” has been saved.` });
                } catch (error) { setNotice({ severity: 'error', text: error.message }); }
                finally { setThemeBusyId(''); }
              }}>
                {ACCOUNT_THEMES.map((item) => <MenuItem key={item.value} value={item.value}>{item.label}</MenuItem>)}
              </Select>
            </FormControl>
            {account.exchange === 'BINANCE' ? <Chip size="small" variant="outlined" sx={{ mt: 1 }} label="USDT-M Futures · margin per coin" /> : <Chip size="small" variant="outlined" sx={{ mt: 1 }} label={`Margin ${marginModeLabel(account.marginMode)}`} />}
            {account.exchange === 'BINANCE' ? <BinanceAccountStatus accountId={account.id} tradingMode={account.tradingMode} /> : null}
            <Typography variant="body2" sx={{ mt: 1.5 }}>Key: {account.apiKeyMasked}</Typography>
            <Typography variant="body2" color="text.secondary">Last check: {account.verifiedAt ? new Date(account.verifiedAt).toLocaleString('en-US') : '—'}</Typography>
            {['BYBIT', 'BINANCE'].includes(account.exchange) && account.tradingMode === 'LIVE' ? <FormControlLabel
              sx={{ mt: 1 }}
              control={<Switch
                color="warning"
                checked={account.liveTradingEnabled === true}
                disabled={liveBusyId === account.id}
                onChange={(event) => {
                  if (event.target.checked) setLiveConfirmation(account);
                  else setLiveTrading(account, false);
                }}
              />}
              label={account.liveTradingEnabled ? 'LIVE allowed' : 'LIVE is prohibited'}
            /> : null}
            {account.exchange === 'BINANCE' ? <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>USDT-M Futures: Dashboard, Market and Grid. The margin mode is determined by each pair's settings in Binance.</Typography> : null}
            <Stack direction="row" spacing={1} sx={{ mt: 1.5 }} alignItems="center" flexWrap="wrap">
              <Button size="small" variant={activeAccountId === account.id ? "contained" : "outlined"} onClick={() => selectAccount(account.id)}>{activeAccountId === account.id ? "Selected" : "Switch"}</Button>
              <Button size="small" startIcon={<EditOutlinedIcon />} onClick={() => { setEditing(account); setAdding(false); }}>Change</Button>
              {account.configured ? <Button size="small" disabled={Boolean(verifyingId)} onClick={() => verifyAccount(account)}>{verifyingId === account.id ? 'Checking the connection...' : 'Check connection'}</Button> : null}
            </Stack>
          </CardContent></Card></Grid>;
        })}
        {!accounts.length ? <Grid size={{ xs: 12 }}><Alert severity="info">Add your first account. After verification, it will become available on the Grid and Dashboard tabs.</Alert></Grid> : null}
      </Grid>
    </CardContent></Card>
    <ConfirmationDialog
      open={Boolean(liveConfirmation)}
      title="Allow LIVE trading"
      description={liveConfirmation ? `CoinHelm will be able to open new live position exposure on account “${liveConfirmation.title}”.` : ''}
      details={[
        'Grid will be able to open new positions, place BUY cells and launch the next cycles.',
        'You can disable new LIVE position exposure at any time using the same switch.',
      ]}
      confirmLabel="Allow LIVE"
      confirmColor="warning"
      busy={Boolean(liveBusyId)}
      onCancel={() => setLiveConfirmation(null)}
      onConfirm={async () => {
        const account = liveConfirmation;
        setLiveConfirmation(null);
        if (account) await setLiveTrading(account, true);
      }}
    />
    <Dialog open={Boolean(adding || editing)} onClose={closeEditor} fullWidth maxWidth="lg" scroll="paper" aria-labelledby="exchange-editor-title">
      <DialogTitle id="exchange-editor-title" sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        {editing ? `Change account ${editing.title}` : 'Add an exchange account'}
        <IconButton aria-label="Close account editor" disabled={editorBusy} onClick={closeEditor}><CloseOutlinedIcon /></IconButton>
      </DialogTitle>
      <DialogContent dividers>
        {adding || editing ? <ExchangeAccountEditor key={editing?.id || 'new'} account={editing} onSaved={saved} onCancel={closeEditor} onBusyChange={setEditorBusy} /> : null}
      </DialogContent>
    </Dialog>
  </Stack>;
}

function OpenAiConnectionCard() {
  const [form, setForm] = useState(emptyAi);
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.getOpenAiConnection().then((data) => {
      if (data.configured || data.baseUrl) setForm({ ...emptyAi, ...data, apiKey: '' });
    }).catch((error) => setNotice({ severity: 'error', text: error.message }));
  }, []);
  const set = (key, value) => setForm((current) => ({ ...current, [key]: value }));
  const save = async () => {
    setBusy(true); setNotice(null);
    try {
      const result = await api.saveOpenAiConnection({
        baseUrl: form.baseUrl, apiKey: form.apiKey, modelId: form.modelId,
        decisionTimeoutSec: form.decisionTimeoutSec === '' ? null : Number(form.decisionTimeoutSec),
        maxOutputTokens: form.maxOutputTokens === '' ? null : Number(form.maxOutputTokens),
        reasoningEffort: form.reasoningEffort || null,
      });
      setForm({ ...emptyAi, ...result, apiKey: '' });
      setNotice({ severity: 'success', text: 'OpenAI: connection saved.' });
    } catch (error) { setNotice({ severity: 'error', text: error.message }); }
    finally { setBusy(false); }
  };
  return <Card><CardContent>
    <Typography variant="h6" fontWeight={900}>OpenAI</Typography>
    <FloatingNotice notice={notice} onClose={() => setNotice(null)} />
    <Grid container spacing={2} sx={{ mt: .5 }}>
      <Grid size={{ xs: 12, md: 4 }}><TextField fullWidth label="Base URL" value={form.baseUrl} onChange={(event) => set('baseUrl', event.target.value)} /></Grid>
      <Grid size={{ xs: 12, md: 4 }}><TextField fullWidth label="API key" type="password" value={form.apiKey} onChange={(event) => set('apiKey', event.target.value)} helperText={form.apiKeyMasked ? `Saved: ${form.apiKeyMasked}` : 'Enter key'} /></Grid>
      <Grid size={{ xs: 12, md: 4 }}><TextField fullWidth label="Model ID" value={form.modelId} onChange={(event) => set('modelId', event.target.value)} /></Grid>
      <Grid size={{ xs: 12, md: 4 }}><TextField fullWidth type="number" label="Timeout, seconds" value={form.decisionTimeoutSec ?? ''} onChange={(event) => set('decisionTimeoutSec', event.target.value)} /></Grid>
      <Grid size={{ xs: 12, md: 4 }}><TextField fullWidth type="number" label="Maximum response length, tokens" value={form.maxOutputTokens ?? ''} onChange={(event) => set('maxOutputTokens', event.target.value)} /></Grid>
      <Grid size={{ xs: 12, md: 4 }}><FormControl fullWidth><InputLabel>Reasoning effort</InputLabel><Select value={form.reasoningEffort || ''} label="Reasoning effort" onChange={(event) => set('reasoningEffort', event.target.value)}><MenuItem value=""><em>Not specified</em></MenuItem><MenuItem value="low">Low</MenuItem><MenuItem value="medium">Average</MenuItem><MenuItem value="high">High</MenuItem></Select></FormControl></Grid>
    </Grid>
    <Button variant="contained" onClick={save} disabled={busy} sx={{ mt: 2 }}>{busy ? 'Saving…' : 'Save'}</Button>
  </CardContent></Card>;
}

export default function ConnectionsPage() {
  return <Stack spacing={2}>
    <Typography variant="h5" fontWeight={900}>Keys and connections</Typography>
    <Alert severity="info">Keys are encrypted before being written. Only the mask is returned to the interface.</Alert>
    <ExchangeAccountsCard />
    {demoState().enabled ? null : <OpenAiConnectionCard />}
  </Stack>;
}
