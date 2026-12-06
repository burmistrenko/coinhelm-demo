import { Chip, Stack, Tooltip, Typography } from '@mui/material';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import { gridWorkingDuration } from '../gridWorkingTime';

export default function GridCoinTitle({ symbol, priceMovePct, priceReference, startedAt, stoppedAt, startedLabel, children }) {
  const hasMove = Number.isFinite(priceMovePct) && priceMovePct !== 0;
  const up = priceMovePct > 0;

  return <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
    <Typography variant="h6" fontWeight={900}>{symbol}</Typography>
    {hasMove ? <Typography
      component="span"
      color={up ? 'success.main' : 'error.main'}
      fontWeight={1000}
      fontSize="1.25rem"
      lineHeight={1}
      title={`Current price ${up ? 'higher' : 'below'} ${priceReference}`}
    >{up ? '↑' : '↓'}</Typography> : null}
    <Tooltip title={startedLabel || ''} arrow describeChild>
      <Typography
        variant="body2"
        color="text.secondary"
        tabIndex={startedLabel ? 0 : undefined}
        sx={{ '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2 } }}
      >
        Running: {gridWorkingDuration(startedAt, stoppedAt)}
      </Typography>
    </Tooltip>
    {children}
  </Stack>;
}

export function GridStrategyBadge({ symbol, label, onClick }) {
  return <Tooltip title="Click to learn how the strategy works" arrow>
    <Chip
      component="button"
      type="button"
      clickable
      size="small"
      variant="outlined"
      icon={<InfoOutlinedIcon />}
      label={label}
      onClick={onClick}
      aria-label={`Strategy description ${symbol}: ${label}`}
      sx={{ cursor: 'pointer', flexShrink: 0, '&:hover': { borderColor: 'primary.main', bgcolor: 'action.selected' }, '&:focus-visible': { outline: '2px solid', outlineColor: 'primary.main', outlineOffset: 2 } }}
    />
  </Tooltip>;
}
