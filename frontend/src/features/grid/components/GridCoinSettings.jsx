import GridManagementOption from './GridManagementOption';
import FormControlLabel from '../../../components/ControlLabel';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, IconButton, Stack, Switch, TextField, Tooltip, Typography } from '@mui/material';
import EditOutlinedIcon from '@mui/icons-material/EditOutlined';
import SettingsOutlinedIcon from '@mui/icons-material/SettingsOutlined';
import StopOutlinedIcon from '@mui/icons-material/StopOutlined';

const labels = {
  PROTECTION: 'Protection',
  MARGIN: 'Margin management',
  PARAMETERS: 'Grid parameters',
  MANAGEMENT: 'Manage',
};

export function GridCoinDialog({ section, symbol, open, onClose, busy, children }) {
  return <Dialog open={open} onClose={busy ? undefined : onClose} fullWidth maxWidth={section === 'MANAGEMENT' ? 'sm' : 'md'}>
    <DialogTitle>{labels[section]} · {symbol}</DialogTitle>
    <DialogContent dividers><Stack spacing={2}>{children}</Stack></DialogContent>
    <DialogActions><Button disabled={busy} onClick={onClose}>Close</Button></DialogActions>
  </Dialog>;
}

// `disabledReason` (optional): readable text shown instead of the label in the tooltip
// while the button is disabled. Callers that do not pass it keep the previous tooltip.
export function GridCoinSettingsButton({ section, symbol, onClick, disabled, edit, disabledReason = '' }) {
  const label = edit ? 'Edit TP/SL' : section === 'PROTECTION' ? 'Protection settings' : labels[section];
  const Icon = edit ? EditOutlinedIcon : SettingsOutlinedIcon;
  return <Tooltip title={disabled && disabledReason ? disabledReason : label}><span><IconButton size="small" aria-label={`${label} ${symbol}`}
    disabled={disabled} onClick={onClick}><Icon fontSize="small" /></IconButton></span></Tooltip>;
}

const factSections = { 'Grid parameters': 'PARAMETERS', Margin: 'MARGIN', Protection: 'PROTECTION' };

// `group` is the untranslated operational fact-group key (not a display prop):
// the i18n compiler localizes `title`/`*Title`/`*Label` props, which broke lookup in EN/UK.
export function GridFactSettingsButton({ group, symbol, onOpen, disabled }) {
  const section = factSections[group];
  return section ? <GridCoinSettingsButton section={section} symbol={symbol} disabled={disabled}
    onClick={() => onOpen(section)} /> : null;
}

export function GridProtectionLink({ symbol, title = 'Auto margin settings', value, onClick, hint = title, color }) {
  return <Tooltip title={hint} arrow><Button variant="text" size="small" onClick={onClick} aria-label={`${title} ${symbol}`}
    sx={{ p: 0, minWidth: 0, textAlign: 'left', justifyContent: 'flex-start', fontWeight: 900, fontSize: 'inherit', lineHeight: 'inherit', color }}>
    {value}
  </Button></Tooltip>;
}

export function GridPositionStatus({ children }) {
  return <Alert severity="info">Grid cycles have stopped. The position remains open on the exchange. A saved TP price alone does not confirm that an exchange TP order exists.{children ? <> {children}</> : null}</Alert>;
}

export function GridProtectionSections({ protection, autoMargin, automation }) {
  return <Stack spacing={2} divider={<Divider />}>
    <GridSettingsSection title="Take Profit and Stop Loss">{protection}</GridSettingsSection>
    <GridSettingsSection title="Auto margin">{autoMargin}</GridSettingsSection>
    {automation ? <GridSettingsSection title="Cell protection and automation">{automation}</GridSettingsSection> : null}
  </Stack>;
}

export function GridSettingsSection({ title, children }) {
  return <Stack spacing={1.5}>
    <Typography component="h3" fontWeight={800}>{title}</Typography>
    {children}
  </Stack>;
}

export function GridAutoMarginSetting({ enabled, disabled, onChange, children }) {
  return <Box>
    <FormControlLabel label="Auto-add margin when liquidation is less than 3% away"
      control={<Switch checked={Boolean(enabled)} disabled={disabled} onChange={event => onChange(event.target.checked)} />} />
    <Typography variant="caption" display="block" color="text.secondary">
      Uses this account’s available USDT after reserves to double the distance to liquidation. If funds are insufficient, adds the available amount. Isolated only.
    </Typography>
    {children ? <Box sx={{ mt: 1 }}>{children}</Box> : null}
  </Box>;
}

export function GridMarginSettings({ children, returns }) {
  return <Stack spacing={2} divider={<Divider />}>
    <GridSettingsSection title="Add margin manually">{children}</GridSettingsSection>
    {returns}
  </Stack>;
}

export function GridMarginAmount({ children, ...field }) {
  return <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5} alignItems={{ sm: 'flex-start' }}>
    <TextField fullWidth size="small" label="Amount, USDT" sx={{ width: { sm: 280 }, flexShrink: 0 }} {...field} />
    {children}
  </Stack>;
}

export function gridLifecycleActions({ positionState, keep, close, closeTitle }) {
  const positionOpen = positionState === 'OPEN';
  return [
    ...(positionOpen ? [{ title: 'Keep position only', text: 'Remove Grid cells and leave the position on the exchange with the current TP/SL.', icon: StopOutlinedIcon, color: 'info', ...keep }] : []),
    {
      title: closeTitle ?? (positionOpen ? 'Stop and close' : 'Stop Grid'),
      text: positionOpen ? 'Cancel Grid cell orders and close the position at market.'
        : 'Cancel Grid cell orders. If a position remains after cancellation, it will be closed at market.',
      icon: StopOutlinedIcon, color: 'error', ...close,
    },
  ];
}

export function GridManagementMenu({ symbol, open, onOpen, onClose, actions, notice, footer, children }) {
  return <>
    <Button size="small" variant="outlined" startIcon={<StopOutlinedIcon color="error" />}
      onClick={onOpen} sx={{ flexShrink: 0 }} aria-label={`Manage ${symbol}`}>Manage</Button>
    <GridCoinDialog section="MANAGEMENT" symbol={symbol} open={open} onClose={onClose}>
      {notice}
      <Stack spacing={1}>
        {actions.map(({ title, text, icon, color, blocked, action }) => <GridManagementOption key={title}
          title={title} text={text} icon={icon} color={color} disabled={blocked}
          onClick={() => { onClose(); action(); }} />)}
        {children}
      </Stack>
      {footer}
    </GridCoinDialog>
  </>;
}

export function GridSettingsFacts({ facts }) {
  return <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, minmax(0, 1fr))' }, gap: 2 }}>
    {facts.map(([label, value, note]) => <Box key={label}>
      <Typography variant="caption" color="text.secondary">{label}</Typography>
      <Typography fontWeight={800}>{value ?? '—'}</Typography>
      {note ? <Typography variant="caption" color="text.secondary">{note}</Typography> : null}
    </Box>)}
  </Box>;
}
