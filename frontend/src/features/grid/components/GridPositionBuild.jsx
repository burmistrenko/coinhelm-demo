import { Stack, Switch, TextField, MenuItem, Typography } from '@mui/material';
import FormControlLabel from '../../../components/ControlLabel';
import { gridPositionBuildDisplay } from '../gridPositionBuildDisplay';

export default function GridPositionBuild({ draft, change, gridType }) {
  const gradual = draft.positionBuildMode === 'GRADUAL';
  const seeded = draft.positionBuildStart === 'SEEDED';
  const opening = gridType === 'SHORT' ? 'SELL' : 'BUY';
  const closing = gridType === 'SHORT' ? 'BUY' : 'SELL';
  const maximum = gridType === 'SHORT' ? draft.buyCells : draft.sellCells;
  return <Stack spacing={1.5}>
    <TextField fullWidth select size="small" label="Position building" value={gradual ? 'GRADUAL' : 'FULL'}
      onChange={event => change('positionBuildMode', event.target.value)}>
      <MenuItem value="FULL">Full initial entry</MenuItem>
      <MenuItem value="GRADUAL">Gradual building</MenuItem>
    </TextField>
    {gradual ? <>
      <FormControlLabel label="Start without a position" control={<Switch checked={!seeded}
        onChange={() => change('positionBuildStart', seeded ? 'FLAT' : 'SEEDED')} />} />
      <FormControlLabel label="Start with a position" control={<Switch checked={seeded}
        onChange={() => change('positionBuildStart', seeded ? 'FLAT' : 'SEEDED')} />} />
      <Typography variant="body2" color="text.secondary">The options are mutually exclusive. {opening} adds quantity; the closing {closing} is created only for a confirmed fill. Average-position or paired closing is selected separately.</Typography>
      <Typography variant="body2" color="text.secondary">Cell quantity remains based on the full budget calculation. Collateral is allocated gradually within the budget window. With no position, one entry cell is allowed initially; subsequent cells require position confirmation and a budget check.</Typography>
      {!seeded ? <Typography variant="body2">Start: 0 cells, no position. Entry ladder: {gridType === 'SHORT' ? draft.sellCells : draft.buyCells} {opening}-cells. The calculation will show cell quantity and position limit. The budget window limits resting orders.</Typography> : null}
      {seeded ? <TextField fullWidth size="small" type="number" required label="Initial position, cells"
        value={draft.initialPositionCells ?? ''} inputProps={{ min: 1, max: maximum, step: 1 }}
        onChange={event => change('initialPositionCells', event.target.value === '' ? null : Number(event.target.value))}
        helperText={`From 1 to ${maximum || 'the closing cell count'} cells, including one overall TP cell. Initial quantity = cell count × quantity per cell.`} /> : null}
    </> : null}
  </Stack>;
}

// Read-only facts; all missing-data handling lives in the pure shared helper.
export function GridPositionBuildFacts({ plan }) {
  const facts = gridPositionBuildDisplay(plan);
  if (!facts) return null;
  return <Stack spacing={0.5} sx={{ my: 1 }}>
    <Typography variant="body2" fontWeight={700}>Gradual building · {facts.startLabel}</Typography>
    <Typography variant="body2">Initial quantity: {facts.quantity} · cells: {facts.cells} · cell quantity: {facts.cell}</Typography>
    <Typography variant="body2">One entry {facts.opening}-cell: {facts.cell} · entry cells in ladder: {facts.ladderCells} · position limit: {facts.maximum}</Typography>
    <Typography variant="caption" color="text.secondary">After startup, only filled entry orders increase the quantity. Closing orders are backed by the actual position.</Typography>
  </Stack>;
}
