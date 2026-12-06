import { Stack, Typography } from '@mui/material';
import { localizedNumberFormat } from '../../../i18n/format';
import { draftGridRange, plannedGridRange } from '../gridRangeDisplay';

const percent = localizedNumberFormat({ maximumFractionDigits: 4 });
export function GridRangeValue({ range }) {
  if (!range) return '—';
  return <Stack component="span">
    <span>−{percent.format(range.downPct)}% … +{percent.format(range.upPct)}%</span>
    <Typography component="span" variant="caption" color="text.secondary">Width: {percent.format(range.widthPct)}%</Typography>
  </Stack>;
}
export function PlannedGridRange({ plan }) {
  return <GridRangeValue range={plannedGridRange(plan)} />;
}
export function GridRangePreview({ draft, gridType }) {
  return <Stack spacing={0.5}>
    <Typography variant="body2" fontWeight={700}>Range from entry / center, % · before rounding</Typography>
    <GridRangeValue range={draftGridRange(draft, gridType)} />
    <Typography variant="caption" color="text.secondary">No leverage multiplier. TP beyond the order ladder is excluded. The calculation shows the exact boundaries after rounding.</Typography>
  </Stack>;
}
