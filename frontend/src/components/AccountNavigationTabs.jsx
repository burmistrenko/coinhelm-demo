import { Tab, Tabs, Typography } from '@mui/material';
import { canUseTradingModules, connectionNeedsAttention } from '../features/exchange/exchangeCapabilities';

export const GRID_NAV_PATH = '/grid';
export const GRID_NAV_REASON_ID = 'grid-navigation-unavailable-reason';

// Pure: why the Grid main-navigation entry is unavailable for the current account state
// ('' = available). Mirrors the AccountGate order and reuses its explanations
// (AccountContext.jsx). A held Retry keeps `error` set in AccountProvider, so the
// entry stays blocked until a reload succeeds. UI-only; no trading/financial effect.
export function gridNavigationUnavailableReason(state) {
  const { loading, error, account } = state || {};
  if (loading) return 'Loading accounts…';
  if (error) return String(error);
  if (!account) return 'Add your exchange account in your profile and test the connection.';
  if (connectionNeedsAttention(account)) {
    return `${account.title}. ${account.verificationStatus === 'key_expired' ? 'The API key has expired.' : 'CoinHelm detected that the exchange denied access to the account.'} Run a connection test in your profile.`;
  }
  if (!canUseTradingModules(account)) return 'Trading modules are not available for this account. Check the selected exchange and connection.';
  return '';
}

const DESKTOP_SX = { display: { xs: 'none', lg: 'flex' } };
const COMPACT_SX = { display: { xs: 'flex', lg: 'none' }, px: 1, '& .MuiTabs-list': { justifyContent: { xs: 'flex-start', sm: 'center' } } };

// Main navigation Tabs for both App sites (desktop in the Toolbar, compact below it).
// Only the Grid entry can be disabled; it then references the shared explanation.
export default function AccountNavigationTabs({ nav, value, onChange, compact = false, unavailableReason = '' }) {
  const gridBlocked = Boolean(unavailableReason);
  // On /grid with Grid blocked, the selected tab would be the disabled Grid button (tabIndex -1),
  // leaving the tablist without a Tab stop. value=false lets MUI Tabs give its default stop to
  // the first tab (Dashboard; only Grid can be disabled and it is never first). Display-only:
  // the route, selected account and onChange are untouched; the real value returns on recovery.
  const tabsValue = gridBlocked && value === GRID_NAV_PATH ? false : value;
  return <Tabs value={tabsValue} onChange={onChange} variant={compact ? 'scrollable' : 'standard'} sx={compact ? COMPACT_SX : DESKTOP_SX}>
    {nav.map(([path, label, icon]) => {
      const disabled = gridBlocked && path === GRID_NAV_PATH;
      return <Tab key={path} value={path} label={label} {...(compact ? { icon, iconPosition: 'start' } : {})}
        disabled={disabled} aria-describedby={disabled ? GRID_NAV_REASON_ID : undefined} />;
    })}
  </Tabs>;
}

// One visible, text-based explanation shared by both navigation sites.
export function GridNavigationUnavailableNotice({ reason }) {
  if (!reason) return null;
  return <Typography id={GRID_NAV_REASON_ID} role="status" variant="caption" color="text.secondary"
    sx={{ display: 'block', px: 2, pb: 1, textAlign: { xs: 'left', sm: 'center' } }}>
    Grid unavailable: {reason}
  </Typography>;
}
