import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { Alert, Button, Chip, MenuItem, Select, Stack, Typography } from '@mui/material';
import { useNavigate } from 'react-router-dom';
import { api, createAccountApi } from '../api/client';
import { canUseTradingModules, connectionNeedsAttention } from '../features/exchange/exchangeCapabilities';
import { clearDashboardWorkspaces } from '../features/dashboard/dashboardWorkspaceState';
import { clearGridWorkspaces } from '../features/grid/gridWorkspaceState';

const AccountContext = createContext(null);
export const ACCOUNTS_CHANGED_EVENT = 'coinhelm-accounts-changed';
export const useAccount = () => useContext(AccountContext);

export function AccountProvider({ userId, children }) {
  useEffect(() => () => { clearDashboardWorkspaces(); clearGridWorkspaces(); }, [userId]);
  const storageKey = `coinhelm-active-account:${userId}`;
  const [accounts, setAccounts] = useState([]);
  const [accountId, setAccountId] = useState(() => window.sessionStorage.getItem(storageKey) || window.localStorage.getItem(storageKey) || '');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const reload = useCallback(async () => {
    // A previous account-list error stays in effect until a reload succeeds, so the
    // selector and trading workspace remain blocked while a retry is still pending.
    try {
      const result = await api.getExchangeAccounts();
      const items = (result.items || []).filter((item) => item.verificationStatus === 'ok' || connectionNeedsAttention(item));
      const verified = items.filter((item) => item.verificationStatus === 'ok');
      setAccounts(items);
      setAccountId((current) => items.some((item) => item.id === current)
        ? current : (verified.find((item) => item.id === result.moduleSelections?.GRID)?.id || verified[0]?.id || items[0]?.id || ''));
      setError('');
    } catch (failure) { setError(failure.message); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => {
    reload();
    window.addEventListener(ACCOUNTS_CHANGED_EVENT, reload);
    return () => window.removeEventListener(ACCOUNTS_CHANGED_EVENT, reload);
  }, [reload]);
  useEffect(() => {
    if (loading || error) return;
    if (accountId) window.sessionStorage.setItem(storageKey, accountId);
    else window.sessionStorage.removeItem(storageKey);
  }, [accountId, storageKey, loading, error]);
  const account = accounts.find((item) => item.id === accountId) || null;
  const scopedApi = useMemo(() => createAccountApi(accountId), [accountId]);
  const selectAccount = (id) => {
    if (accounts.some((item) => item.id === id)) setAccountId(id);
  };
  return <AccountContext.Provider value={{ accounts, account, accountId, selectAccount, loading, error, reload, api: scopedApi }}>{children}</AccountContext.Provider>;
}

export function AccountSelector() {
  const { accounts, account, accountId, selectAccount, loading, error } = useAccount();
  const navigate = useNavigate();
  const modeColor = account?.tradingMode === 'LIVE' ? 'warning' : 'info';
  if (!accounts.length) return <Button color="inherit" onClick={() => navigate('/connections')}>{loading ? 'Accounts…' : 'Add account'}</Button>;
  return <Select size="small" value={accountId} disabled={loading || Boolean(error)} onChange={(event) => selectAccount(event.target.value)} aria-label="Trading account"
    renderValue={() => <Stack direction="row" spacing={1} alignItems="center"><Typography variant="body2" noWrap sx={{ minWidth: 0 }}>{account?.title} · {account?.exchange}</Typography><Chip size="small" label={account?.tradingMode === 'LIVE' ? 'Live' : 'Demo'} color={modeColor} sx={{ flexShrink: 0, fontWeight: 700 }} /></Stack>}
    sx={{
      minWidth: 160, flexGrow: { xs: 1, md: 0 }, maxWidth: { xs: 240, md: 320 },
      '& .MuiOutlinedInput-notchedOutline, &:hover .MuiOutlinedInput-notchedOutline, &.Mui-focused .MuiOutlinedInput-notchedOutline, &.Mui-disabled .MuiOutlinedInput-notchedOutline': {
        borderWidth: '2px', borderColor: 'primary.main',
      },
    }}>
    {accounts.map((item) => <MenuItem key={item.id} value={item.id}>{item.title} · {item.exchange} · {item.tradingMode === 'LIVE' ? 'Live' : 'Demo'}</MenuItem>)}
  </Select>;
}

export function AccountGate({ children, positions = false }) {
  const { account, loading, error, reload } = useAccount();
  const navigate = useNavigate();
  if (loading) return <Typography color="text.secondary">Loading accounts…</Typography>;
  if (error) return <Stack spacing={2}><Alert severity="warning">{error}</Alert><Button onClick={reload}>Retry</Button></Stack>;
  if (!account) return <Alert severity="info" action={<Button color="inherit" onClick={() => navigate('/connections')}>Add account</Button>}>Add your exchange account in your profile and test the connection.</Alert>;
  if (connectionNeedsAttention(account)) return <Alert severity="warning" action={<Button color="inherit" onClick={() => navigate('/connections')}>Keys and connections</Button>}>
    {account.title}. {account.verificationStatus === 'key_expired' ? 'The API key has expired.' : 'CoinHelm detected that the exchange denied access to the account.'} {positions ? 'The number of positions has not been confirmed. ' : ''}Run a connection test in your profile.
  </Alert>;
  if (!canUseTradingModules(account)) return <Alert severity="info" action={<Button color="inherit" onClick={() => navigate('/connections')}>Keys and connections</Button>}>Trading modules are not available for this account. Check the selected exchange and connection.</Alert>;
  return children(account);
}
