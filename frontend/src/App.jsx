import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import LanguageSelector from './i18n/LanguageSelector';
import { enUS, ukUA } from '@mui/material/locale';
import {
  AppBar, Box, Button, CircularProgress, Container, CssBaseline, Divider, IconButton, Menu, MenuItem, Stack, ThemeProvider, Toolbar, Typography,
} from '@mui/material';
import AccountNavigationTabs, { GridNavigationUnavailableNotice, gridNavigationUnavailableReason } from './components/AccountNavigationTabs';
import AssessmentOutlinedIcon from '@mui/icons-material/AssessmentOutlined';
import AccountCircleOutlinedIcon from '@mui/icons-material/AccountCircleOutlined';
import AdminPanelSettingsOutlinedIcon from '@mui/icons-material/AdminPanelSettingsOutlined';
import CalculateOutlinedIcon from '@mui/icons-material/CalculateOutlined';
import DashboardOutlinedIcon from '@mui/icons-material/DashboardOutlined';
import GridViewOutlinedIcon from '@mui/icons-material/GridViewOutlined';
import LogoutOutlinedIcon from '@mui/icons-material/LogoutOutlined';
import ManageAccountsOutlinedIcon from '@mui/icons-material/ManageAccountsOutlined';
import SailingOutlinedIcon from '@mui/icons-material/SailingOutlined';
import SettingsOutlinedIcon from '@mui/icons-material/SettingsOutlined';
import ShowChartOutlinedIcon from '@mui/icons-material/ShowChartOutlined';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { api } from './api/client';
import { DEFAULT_THEME, userTheme } from './app/themePreference';
import { AccountGate, AccountProvider, AccountSelector, useAccount } from './app/AccountContext';
import {
  AUTH_VIEW, authViewState, bootstrapErrorMessage, isDefinitiveAuthFailure,
} from './app/authBootstrap';
import AdminPage from './pages/AdminPage';
import AnalysisReportsPage from './pages/AnalysisReportsPage';
import CalculatorPage from './pages/CalculatorPage';
import ConnectionsPage from './pages/ConnectionsPage';
import DashboardPage from './pages/DashboardPage';
import GridPage from './pages/GridPage';
import LoginPage from './pages/LoginPage';
import MarketPage from './pages/MarketPage';
import ProfilePage from './pages/ProfilePage';
import LiquidationAlarm from './features/liquidation/components/LiquidationAlarm';
import LiquidationAlarmProvider, { LiquidationMonitorErrors } from './features/liquidation/components/LiquidationAlarmProvider';
import { buildTheme } from './app/theme';
import { NotificationProvider } from './components/FloatingNotice';
import GridOperationsProvider, { GridOperationsNotice } from './features/grid/components/GridOperationsProvider';

const nav = [
  ['/', 'Dashboard', <DashboardOutlinedIcon key="dashboard" fontSize="small" />],
  ['/market', 'Market', <ShowChartOutlinedIcon key="market" fontSize="small" />],
  ['/grid', 'Grid', <GridViewOutlinedIcon key="grid" fontSize="small" />],
  ['/calculator', 'Calculator', <CalculateOutlinedIcon key="calculator" fontSize="small" />],
  ['/analysis-and-reports', 'Analysis and reports', <AssessmentOutlinedIcon key="analysis-and-reports" fontSize="small" />],
];

function Shell({ user, onLogout }) {
  useTranslation();
  const accountState = useAccount();
  const { accountId } = accountState;
  // Grid main-navigation entry only; the /grid route itself stays protected by its own gate.
  const gridNavReason = gridNavigationUnavailableReason(accountState);
  const location = useLocation();
  const navigate = useNavigate();
  const marketVisible = location.pathname === '/market';
  const [marketAccount, setMarketAccount] = useState(() => marketVisible ? accountId : null);
  useEffect(() => { if (marketVisible) setMarketAccount(accountId); }, [marketVisible, accountId]);
  const [anchor, setAnchor] = useState(null);
  const tabValue = nav.some(([path]) => path === location.pathname) ? location.pathname : false;
  const go = (path) => { setAnchor(null); navigate(path); };
  return <Box sx={{ minHeight: '100vh' }}>
    <AppBar position="sticky" elevation={0} sx={{ bgcolor: 'background.default', backgroundImage: 'none', borderBottom: '1px solid', borderColor: 'divider' }}>
      <Toolbar sx={{ gap: { xs: 1, md: 2 }, display: { xs: 'flex', lg: 'grid' }, gridTemplateColumns: 'minmax(0, 1fr) auto minmax(0, 1fr)' }}>
        <Button color="inherit" startIcon={<SailingOutlinedIcon />} onClick={() => navigate('/')} sx={{ justifySelf: 'start', minWidth: { xs: 40, sm: 64 }, fontSize: 20, fontWeight: 900, color: 'primary.main', '& .MuiButton-startIcon': { mr: { xs: 0, sm: 1 } } }} aria-label="CoinHelm"><Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>CoinHelm</Box></Button>
        <AccountNavigationTabs nav={nav} value={tabValue} onChange={(_, value) => navigate(value)} unavailableReason={gridNavReason} />
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 1, minWidth: 0, ml: { xs: 'auto', lg: 0 } }}>
        <LanguageSelector /><AccountSelector />{location.pathname !== '/' ? <LiquidationAlarm compact /> : null}
        <IconButton color="inherit" onClick={(event) => setAnchor(event.currentTarget)}><AccountCircleOutlinedIcon /></IconButton>
        </Box>
        <Menu anchorEl={anchor} open={Boolean(anchor)} onClose={() => setAnchor(null)} anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }} transformOrigin={{ vertical: 'top', horizontal: 'right' }}>
          <MenuItem disabled>{user.email}</MenuItem><Divider />
          <MenuItem onClick={() => go('/profile')}><ManageAccountsOutlinedIcon fontSize="small" sx={{ mr: 1 }} />Profile and password</MenuItem>
          <MenuItem onClick={() => go('/connections')}><SettingsOutlinedIcon fontSize="small" sx={{ mr: 1 }} />Keys and connections</MenuItem>
          {user.role === 'admin' ? <MenuItem onClick={() => go('/admin')}><AdminPanelSettingsOutlinedIcon fontSize="small" sx={{ mr: 1 }} />Administration</MenuItem> : null}
          <MenuItem onClick={onLogout}><LogoutOutlinedIcon fontSize="small" sx={{ mr: 1 }} />Sign out</MenuItem>
        </Menu>
      </Toolbar>
      <AccountNavigationTabs nav={nav} value={tabValue} onChange={(_, value) => navigate(value)} compact unavailableReason={gridNavReason} />
      <GridNavigationUnavailableNotice reason={gridNavReason} />
    </AppBar>
    <GridOperationsNotice />
    <Container maxWidth="xl" sx={{ py: { xs: 2, md: 4 } }}>
      <LiquidationMonitorErrors />
      {(marketVisible || marketAccount === accountId) ? <Box hidden={!marketVisible} sx={{ display: marketVisible ? 'block' : 'none' }}>
        <AccountGate>{() => <MarketPage key={accountId} />}</AccountGate>
      </Box> : null}
      <Routes key={location.pathname === "/analysis-and-reports" ? "analysis-and-reports" : accountId}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/market" element={null} />
        <Route path="/grid" element={<GridPage />} />
        <Route path="/calculator" element={<CalculatorPage />} />
        <Route path="/analysis-and-reports" element={<AnalysisReportsPage />} />
        <Route path="/profile" element={<ProfilePage user={user} />} />
        <Route path="/connections" element={<ConnectionsPage />} />
        <Route path="/admin" element={user.role === 'admin' ? <AdminPage /> : <Navigate to="/" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Container>
  </Box>;
}

function AccountAppearance({ user, onLogout }) {
  const { i18n } = useTranslation();
  const { account } = useAccount();
  const theme = useMemo(() => buildTheme(userTheme(account), (i18n.language === 'uk' ? ukUA : enUS)), [account?.theme, i18n.language]);
  return <ThemeProvider theme={theme}><CssBaseline /><NotificationProvider><Shell user={user} onLogout={onLogout} /></NotificationProvider></ThemeProvider>;
}

function Root() {
  const { i18n } = useTranslation();
  const [themeName, setThemeName] = useState(DEFAULT_THEME);
  const [user, setUser] = useState(null);
  const [booting, setBooting] = useState(true);
  const [bootstrapError, setBootstrapError] = useState('');
  const [bootstrapAttempt, setBootstrapAttempt] = useState(0);
  const theme = useMemo(() => buildTheme(themeName, (i18n.language === 'uk' ? ukUA : enUS)), [themeName, i18n.language]);
  useEffect(() => {
    const expire = () => { setUser(null); setThemeName(DEFAULT_THEME); setBootstrapError(''); setBooting(false); };
    window.addEventListener(api.authExpiredEvent, expire);
    return () => window.removeEventListener(api.authExpiredEvent, expire);
  }, []);
  useEffect(() => {
    let active = true;
    const bootstrap = async () => {
      setBooting(true);
      setBootstrapError('');
      try {
        if (api.hasToken()) await api.ensureRefreshSession();
        await api.restoreSession();
        const me = await api.me();
        if (active) { setUser(me.user); }
      } catch (error) {
        if (!active) return;
        if (isDefinitiveAuthFailure(error)) {
          api.clearToken();
          setUser(null);
          setThemeName(DEFAULT_THEME);
        } else {
          setBootstrapError(bootstrapErrorMessage(error));
        }
      } finally {
        if (active) setBooting(false);
      }
    };
    bootstrap();
    return () => { active = false; };
  }, [bootstrapAttempt]);
  const login = async (email, password) => {
    const result = await api.login(email, password);
    setUser(result.user);
  };
  const logout = () => { setUser(null); setThemeName(DEFAULT_THEME); void api.logout(); };
  const view = authViewState({ booting, user, bootstrapError });
  return <ThemeProvider theme={theme}><CssBaseline />
    {view === AUTH_VIEW.BOOTING || view === AUTH_VIEW.ERROR
      ? <Box sx={{ position: 'fixed', top: 16, right: 16, zIndex: 1500 }}><LanguageSelector /></Box> : null}
    {view === AUTH_VIEW.BOOTING
      ? <Box sx={{ minHeight: '100vh', display: 'grid', placeItems: 'center' }}><CircularProgress /></Box>
      : view === AUTH_VIEW.ERROR
        ? <Box sx={{ minHeight: '100vh', display: 'grid', placeItems: 'center', p: 3 }}>
          <Stack spacing={2} alignItems="center" maxWidth={560} textAlign="center">
            <SailingOutlinedIcon color="primary" sx={{ fontSize: 48 }} />
            <Typography variant="h5" fontWeight={900}>CoinHelm is temporarily unavailable</Typography>
            <Typography color="text.secondary">{bootstrapError}</Typography>
            <Button variant="contained" onClick={() => setBootstrapAttempt((value) => value + 1)}>Retry</Button>
          </Stack>
        </Box>
        : view === AUTH_VIEW.APP
          ? <AccountProvider key={user.id} userId={user.id}><GridOperationsProvider><LiquidationAlarmProvider><AccountAppearance user={user} onLogout={logout} /></LiquidationAlarmProvider></GridOperationsProvider></AccountProvider>
          : <NotificationProvider><LoginPage onLogin={login} /></NotificationProvider>}
  </ThemeProvider>;
}

export default function App() {
  return <BrowserRouter><Root /></BrowserRouter>;
}
