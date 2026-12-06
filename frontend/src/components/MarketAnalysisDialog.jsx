import { useEffect, useState } from 'react';
import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, Link, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material';

function formattedText(content) {
  return String(content || '').split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g).map((part, index) => {
    if (part.startsWith('**') && part.endsWith('**')) return <strong data-i18n-verbatim key={index}>{part.slice(2, -2)}</strong>;
    if (part.startsWith('*') && part.endsWith('*')) return <em data-i18n-verbatim key={index}>{part.slice(1, -1)}</em>;
    return part;
  });
}

function metric(value, digits = 2) {
  if (value === null || value === undefined || value === '') return '—';
  const number = Number(value);
  return Number.isFinite(number) ? new Intl.NumberFormat('en-US', { maximumFractionDigits: digits }).format(number) : '—';
}

function cappedRecovery(value) {
  return value === null || value === undefined ? '—' : percent(Math.min(1, Number(value)));
}

function percent(value) {
  return value === null || value === undefined ? '—' : `${metric(Number(value) * 100, 2)}%`;
}

export default function MarketAnalysisDialog({ item, open, onClose }) {
  const [selectedFact, setSelectedFact] = useState(null);
  useEffect(() => { setSelectedFact(null); }, [item?.id, open]);
  if (!item) return null;
  return <Dialog open={open} onClose={onClose} fullWidth maxWidth={item.kind === 'VOLATILITY' && item.period === '30d' ? 'lg' : 'md'}>
    <DialogTitle>{item.title}</DialogTitle>
    <DialogContent>
      <Typography variant="caption" color="text.secondary">
        {item.kind === 'NEWS' ? 'News in 24 hours' : `Volatility ${item.period}`} · {item.exchange} · {new Date(item.createdAt).toLocaleString('en-US')}
      </Typography>
      {item.kind === 'VOLATILITY' ? <Box sx={{ mt: 2 }}>
        <Typography fontWeight={800} sx={{ mb: 1 }}>CoinHelm calculation</Typography>
        <Typography variant="body2" sx={{ mb: 1 }}>{item.metadata?.universe === 'age_liquidity'
          ? `By age and liquidity · age ≥ ${metric(item.metadata.minAgeDays, 0)} days · 24h turnover ≥ ${metric(item.metadata.minQuoteVolume24h, 0)} USDT`
          : 'All coins'}</Typography>
        {item.metadata?.statistics ? <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
          Available: {item.metadata.statistics.available} · Passed the age filter: {item.metadata.statistics.agePassed} · Passed the liquidity filter: {item.metadata.statistics.liquidityPassed}
          {item.period === '30d' ? ` · Candidates after the filter: ${item.metadata.statistics.liquidityPassed} · Selected by turnover for calculation: ${item.metadata.statistics.selectedByVolume}` : ''}
          {' · '}Calculated: {item.metadata.statistics.calculated} · Shown: {item.metadata.statistics.shown}
        </Typography> : null}
        {item.facts?.length ? <>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
            {item.period === '24h'
              ? 'Ranked by the absolute price change over 24 hours. Turnover and price come from the same exchange snapshot.'
              : 'Ranked by the mean absolute hourly change in closing price. Up to 80 pairs with the highest current daily turnover are selected in the chosen mode. Candle count shows the number of available observations.'}
          </Typography>
          {item.period === '30d' ? <Box component="details" sx={{ mb: 2, fontSize: 13, color: 'text.secondary' }}>
            <Box component="summary" sx={{ cursor: 'pointer' }}>What the recovery metrics mean</Box>
            <Typography variant="body2" sx={{ mt: 1 }}>Chop = 1 – movement efficiency in 6 and 24 hour windows; the median of the windows is shown, this is not the Choppiness Index. Trend Risk - the proportion of 24-hour windows with efficiency not lower than a given threshold. Recovery is the maximum reversal of the change from the end of the original movement, divided by its size; display is limited to 100%. Old indicators are available by clicking on the coin.</Typography>
            <Typography variant="body2" sx={{ mt: 1 }}>{item.metadata?.movementAnalysis ? `Threshold: ${metric(item.metadata.movementAnalysis.significantMoveThreshold, 4)}% · window: ${item.metadata.movementAnalysis.lookAheadHours} h. Only full windows are taken into account. Quantiles - with linear interpolation. Trend Risk threshold: ${metric(item.metadata.movementAnalysis.trendEfficiencyThreshold, 4)}. The same candles are used, including the current unfinished one. Click the coin for details.` : 'New metrics were not saved in this report. A dash means no data.'}</Typography>
          </Box> : null}
          <TableContainer sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1.5 }}><Table size="small">
            <TableHead><TableRow>{item.period === '24h' ? <TableCell>№</TableCell> : null}<TableCell>Coin</TableCell><TableCell align="right">{item.period === '24h' ? '|Change|, %' : 'Average per hour, %'}</TableCell>{item.period === '30d' ? <><TableCell align="right">Median Chop 6h</TableCell><TableCell align="right">Median Chop 24h</TableCell><TableCell align="right">Trend Risk 24h</TableCell><TableCell align="right">Median recovery</TableCell><TableCell align="right">Recovery ≥50%</TableCell></> : null}{item.period === '24h' ? <TableCell align="right">Turnover, USDT</TableCell> : null}{item.period === '24h' ? <TableCell align="right">Price, USDT</TableCell> : null}</TableRow></TableHead>
            <TableBody>{item.facts.map((fact, index) => <TableRow key={`${fact.symbol}-${index}`}>
              {item.period === '24h' ? <TableCell>{index + 1}</TableCell> : null}<TableCell sx={{ fontWeight: 700 }}>{item.period === '30d' ? <Button size="small" color="inherit" onClick={() => setSelectedFact(fact)} sx={{ p: 0, minWidth: 0, fontWeight: 800, justifyContent: 'flex-start' }}>{fact.symbol}</Button> : fact.symbol}{item.period === '24h' && fact.ageDays !== undefined ? <Typography variant="caption" display="block" color="text.secondary">{metric(fact.ageDays, 0)} days · {metric(fact.quoteVolume24h, 0)} USDT / 24h</Typography> : null}</TableCell>
              <TableCell align="right">{metric(item.period === '24h' ? fact.changePct : fact.meanAbsHourlyPct, 4)}</TableCell>
              {item.period === '30d' ? <>
                <TableCell align="right">{percent(fact.movement?.rolling?.choppiness6h?.median)}</TableCell>
                <TableCell align="right">{percent(fact.movement?.rolling?.choppiness24h?.median)}</TableCell>
                <TableCell align="right">{percent(fact.movement?.rolling?.trendWindowRate24h)}</TableCell>
                <TableCell align="right">{cappedRecovery(fact.movement?.recovery?.median)}</TableCell>
                <TableCell align="right">{percent(fact.movement?.recovery?.rate50)}</TableCell>
              </> : null}
              {item.period === '24h' ? <TableCell align="right">{metric(fact.turnoverUsdt, 0)}</TableCell> : null}
              {item.period === '24h' ? <TableCell align="right">{metric(fact.lastPrice, 8)}</TableCell> : null}
            </TableRow>)}</TableBody>
          </Table></TableContainer>
        </> : item.metadata?.universe === 'age_liquidity' ? <Alert severity="info">There are no calculated coins for the specified thresholds. The criteria have not been relaxed.</Alert> : <Alert severity="info">In this old report, only the tickers were preserved: {item.symbols?.join(', ') || 'list not available'}. The numbers from the original calculation were not saved.</Alert>}
      </Box> : null}
      {item.kind === 'NEWS' && item.aiError ? <Alert severity="warning" sx={{ mt: 2 }}>AI explanation not available: {item.aiError}. CoinHelm calculation saved.</Alert> : null}
      {item.kind === 'NEWS' && item.content ? <Box sx={{ mt: 2 }}><Typography fontWeight={800} sx={{ mb: 1 }}>AI Opinion and Analysis</Typography><Typography data-i18n-verbatim sx={{ whiteSpace: 'pre-wrap', lineHeight: 1.7 }}>{formattedText(item.content)}</Typography></Box> : null}
      {item.kind === 'VOLATILITY' && (item.content || item.prompt) ? <Box component="details" sx={{ mt: 2 }}>
        <Box component="summary" sx={{ cursor: 'pointer', fontWeight: 700 }}>Archived AI explanation from an old report</Box>
        {item.content ? <Typography data-i18n-verbatim sx={{ whiteSpace: 'pre-wrap', mt: 1 }}>{formattedText(item.content)}</Typography> : null}
        {item.prompt ? <Typography data-i18n-verbatim component="pre" sx={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', fontFamily: 'inherit', fontSize: 13 }}>{item.prompt}</Typography> : null}
      </Box> : null}
      {item.sources?.length ? <><Divider sx={{ my: 2 }} /><Typography fontWeight={800}>Sources</Typography><Stack sx={{ mt: 1 }} spacing={.75}>
        {item.sources.map((source) => <Link data-i18n-verbatim key={source.url} href={source.url} target="_blank" rel="noreferrer">{source.title || source.url}</Link>)}
      </Stack></> : null}
    </DialogContent>
    <Dialog open={Boolean(selectedFact)} onClose={() => setSelectedFact(null)} fullWidth maxWidth="sm">
      <DialogTitle>{selectedFact?.symbol} · movement recovery</DialogTitle>
      <DialogContent>
        {!selectedFact?.movement ? <Alert severity="info">Recovery metrics were not saved in this report.</Alert> : <>
          {selectedFact.movement.status !== 'ok' ? <Alert severity="info" sx={{ mb: 2 }}>The hourly series is incomplete or contains invalid candles. Additional metrics were not calculated.</Alert> : null}
          <Box sx={{ display: 'grid', gridTemplateColumns: '1fr auto', gap: 1.5 }}>
            {[
              ['Average price movement / hour', `${metric(selectedFact.meanAbsHourlyPct, 4)}%`],
              ['Change of direction', percent(selectedFact.movement.directionChangeRate)],
              ['Movement efficiency', percent(selectedFact.movement.efficiencyRatio)],
              ['Recovery (Choppiness)', percent(selectedFact.movement.choppinessRatio)],
              ...([6, 24].flatMap((hours) => [
                [`Median Chop ${hours}h`, percent(selectedFact.movement.rolling?.[`choppiness${hours}h`]?.median)],
                [`Chop ${hours}h · p25 / p75`, `${percent(selectedFact.movement.rolling?.[`choppiness${hours}h`]?.p25)} / ${percent(selectedFact.movement.rolling?.[`choppiness${hours}h`]?.p75)}`],
                [`Valid ${hours}h windows`, metric(selectedFact.movement.rolling?.[`choppiness${hours}h`]?.validWindows, 0)],
                [`Excluded ${hours}h windows`, selectedFact.movement.rolling?.[`choppiness${hours}h`] ? `${selectedFact.movement.rolling[`choppiness${hours}h`].excludedFlatWindows} with no price movement / ${selectedFact.movement.rolling[`choppiness${hours}h`].excludedGapWindows} with missing data` : '—'],
              ])),
              ['Trend Risk 24h', percent(selectedFact.movement.rolling?.trendWindowRate24h)],
              ['Median recovery', cappedRecovery(selectedFact.movement.recovery?.median)],
              ['Recovery ≥25%', percent(selectedFact.movement.recovery?.rate25)],
              ['Recovery ≥50%', percent(selectedFact.movement.recovery?.rate50)],
              ['Recovery ≥75%', percent(selectedFact.movement.recovery?.rate75)],
              ['Significant movements', metric(selectedFact.movement.significantMovesCount, 0)],
              ['With full observation window', metric(selectedFact.movement.evaluatedMovesCount, 0)],
              ['Moves followed by a reversal', metric(selectedFact.movement.reversedMovesCount, 0)],
              ['Share of moves followed by a reversal', percent(selectedFact.movement.reversalRate)],
              ['Without full window', metric(selectedFact.movement.unobservedMovesCount, 0)],
              ['Candles', metric(selectedFact.candleCount, 0)],
              ['Contract age, days', metric(selectedFact.ageDays, 0)],
              ['24h turnover, USDT', metric(selectedFact.quoteVolume24h, 0)],
            ].map(([label, value]) => <Box key={label} sx={{ display: 'contents' }}><Typography variant="body2" color="text.secondary">{label}</Typography><Typography variant="body2" fontWeight={700}>{value}</Typography></Box>)}
          </Box>
          <Typography variant="caption" display="block" color="text.secondary" sx={{ mt: 2 }}>Threshold {metric(item.metadata?.movementAnalysis?.significantMoveThreshold, 4)}% · window {item.metadata?.movementAnalysis?.lookAheadHours ?? '—'} h. Indicators describe movement and are not included in trading decisions.</Typography>
        </>}
      </DialogContent>
      <DialogActions><Button onClick={() => setSelectedFact(null)}>View report</Button></DialogActions>
    </Dialog>
    <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
  </Dialog>;
}
