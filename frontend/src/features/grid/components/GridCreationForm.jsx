import { GridRangePreview } from './GridRangeDisplay';
import ExchangeFeeFields from '../../exchange/components/ExchangeFeeFields';
import GridPositionBuild from './GridPositionBuild';
import FormControlLabel from '../../../components/ControlLabel';
import {
  Autocomplete, Box, Button, Card, CardContent, Checkbox, Chip, Divider,
  Stack, Switch, TextField, Typography,
} from '@mui/material';
import CalculateOutlinedIcon from '@mui/icons-material/CalculateOutlined';
import PlayArrowOutlinedIcon from '@mui/icons-material/PlayArrowOutlined';
import SaveOutlinedIcon from '@mui/icons-material/SaveOutlined';
import { coinName, normalizeSymbol } from '../../market/marketComparison';

export function GridCreationFields({ children }) {
  return <Box sx={{
    display: 'grid', gap: 2, alignItems: 'start',
    gridTemplateColumns: { xs: 'minmax(0, 1fr)', sm: 'repeat(2, minmax(0, 1fr))' },
  }}>{children}</Box>;
}

export function GridCreationNumber({ onValue, value, ...props }) {
  return <TextField fullWidth size="small" type="number" {...props}
    value={value ?? ''} onChange={event => onValue(event.target.value)} />;
}

export function GridCreationProtectionFields({ takeProfit, stopLoss, children }) {
  const { unit: tpUnit = '%', label: tpLabel, ...tp } = takeProfit;
  const { unit: slUnit = '%', ...sl } = stopLoss || {};
  return <GridCreationFields>
    <GridCreationNumber label={tpLabel ?? `Take Profit, ${tpUnit}`} {...tp} />
    {stopLoss ? <GridCreationNumber label={`Stop Loss, ${slUnit}`} {...sl} /> : null}
    {children}
  </GridCreationFields>;
}

export function GridCreationSymbols({ options, value, onChange, blocked = [], max = 1, disabled }) {
  const blockedSet = new Set(blocked);
  const label = symbol => `${coinName(symbol)} / USDT`;
  return <Autocomplete multiple freeSolo forcePopupIcon filterSelectedOptions
    disabled={disabled} options={options} value={value}
    getOptionLabel={label}
    getOptionDisabled={symbol => blockedSet.has(symbol) || value.length >= max}
    onChange={(_, next) => onChange([...new Set(next.map(normalizeSymbol).filter(Boolean))]
      .filter(symbol => value.includes(symbol) || !blockedSet.has(symbol)).slice(0, max))}
    renderOption={(props, symbol, { selected }) => {
      const { key, ...rest } = props;
      return <li key={key} {...rest}>
        {max > 1 ? <Checkbox checked={selected} sx={{ mr: 1 }} /> : null}
        {label(symbol)}{blockedSet.has(symbol) ? ' · already running' : ''}
      </li>;
    }}
    renderTags={(values, getTagProps) => values.map((symbol, index) => {
      const { key, ...tag } = getTagProps({ index });
      return <Chip key={key} {...tag} size="small" label={coinName(symbol)} />;
    })}
    renderInput={params => <TextField {...params} label="Grid coins"
      helperText={max === 1 ? 'One coin per grid. To use a custom ticker, type it and press Enter.' : 'Select from the list or enter a ticker and press Enter.'} />} />;
}

export function GridCreationAutoMargin({ enabled, onChange, disabled }) {
  return <Box>
    <FormControlLabel label="Auto-add margin when liquidation is less than 3% away"
      control={<Switch checked={Boolean(enabled)} disabled={disabled} onChange={event => onChange(event.target.checked)} />} />
    <Typography variant="body2" color="text.secondary">
      Uses this account’s available USDT beyond the grid budget to double the distance to liquidation. If funds are insufficient, adds the available amount. Isolated only.
    </Typography>
  </Box>;
}

function GridCreationSection({ title, children }) {
  return <Stack spacing={1.5}>
    <Typography component="h3" fontWeight={800}>{title}</Typography>
    {children}
  </Stack>;
}

export function GridCreationForm({
  disabled, busy, symbols, budget, budgetOptions, coinDetails, draft, change, gridFields, gridDetails, gridType = 'LONG',
  hideStep = false, showDemoFees, feeChange = change, protectionFields, protectionDetails, automation,
  canCalculate, onCalculate, onSave, canStart, onStart, adding, actionError, feedback, result,
}) {
  return <Card variant="outlined"><CardContent component="fieldset"
    disabled={disabled || busy} inert={disabled} sx={{ border: 0, minWidth: 0, m: 0 }}>
    <Stack spacing={2.5} divider={<Divider />}>
      <GridCreationSection title="Coins and budget">
        <GridCreationSymbols {...symbols} disabled={disabled || busy} />
        <GridCreationFields>
          {budget ? <GridCreationNumber label="Budget per coin, USDT" {...budget} /> : null}
          {budgetOptions}
        </GridCreationFields>
        {coinDetails}
      </GridCreationSection>
      <GridCreationSection title="Grid parameters">
        <GridCreationFields>
          <GridCreationNumber label="Leverage" value={draft.leverage} onValue={value => change('leverage', value)} />
          {hideStep ? null : <GridCreationNumber label="Grid step, %" value={draft.stepPct}
            inputProps={{ min: 0, step: 0.01 }} helperText="Distance between levels. The exchange rounds prices to its tick size."
            onValue={value => change('stepPct', value)} />}
          <GridCreationNumber label="Minimum profit per cell, USDT" value={draft.minNetProfitUsdt}
            onValue={value => change('minNetProfitUsdt', value)} />
          {gridFields}
        </GridCreationFields>
        {hideStep ? null : <GridRangePreview draft={draft} gridType={gridType} />}
        {gridDetails}
        {gridType !== 'NEUTRAL' ? <GridPositionBuild draft={draft} change={change} gridType={gridType} /> : null}
        <ExchangeFeeFields symbols={symbols.value} />
      </GridCreationSection>
      <GridCreationSection title="Protection">
        {protectionFields}
        <GridCreationAutoMargin enabled={draft.autoMarginEnabled}
          onChange={value => change('autoMarginEnabled', value)} disabled={disabled || busy} />
        {protectionDetails}
      </GridCreationSection>
      {automation}
      <Stack spacing={1.5}>
        {actionError}
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1.5}>
          <Button variant="outlined" startIcon={<CalculateOutlinedIcon />}
            disabled={disabled || busy || !canCalculate} onClick={onCalculate}>Calculate grid</Button>
          {onSave ? <Button variant="outlined" startIcon={<SaveOutlinedIcon />}
            disabled={disabled || busy} onClick={onSave}>Save</Button> : null}
          <Button variant="contained" color="success" startIcon={<PlayArrowOutlinedIcon />}
            disabled={disabled || busy || !canStart} onClick={onStart}>{adding ? 'Add to Grid' : 'Start Grid'}</Button>
        </Stack>
        {feedback}
        {result ? <GridCreationSection title="Calculation result">{result}</GridCreationSection> : null}
      </Stack>
    </Stack>
  </CardContent></Card>;
}
