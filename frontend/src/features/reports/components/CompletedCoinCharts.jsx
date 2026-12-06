import { Box, Card, CardContent, Stack, Typography } from '@mui/material';
import { reportSignedMoney } from '../analysisReports';

const warmColors = ['#ff7145', '#ffba42', '#f24d72', '#ffd66d', '#d94b39'];
const coolColors = ['#7185a5', '#a7b6cc', '#62789d', '#8a8ba9', '#bac4cf'];

function CoinLegend({ coins, colors }) {
  return <Stack component="ol" role="list" spacing={0.75} sx={{ listStyle: 'none', p: 0, m: 0 }}>
    {coins.map((coin, index) => <Stack component="li" direction="row" alignItems="center" spacing={1} key={coin.symbol}>
      <Box aria-hidden="true" sx={{ width: 10, height: 10, borderRadius: '50%', bgcolor: colors[index], flexShrink: 0 }} />
      <Typography variant="body2" fontWeight={700} sx={{ flex: 1, overflowWrap: 'anywhere' }}>{coin.symbol}</Typography>
      <Typography variant="body2" sx={{ fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{reportSignedMoney(coin.net)} USDT</Typography>
    </Stack>)}
  </Stack>;
}

function CoinChart({ title, coins, colors, emptyText, inverse = false }) {
  const values = coins.map((coin) => Number(coin.net));
  let weights = values;
  if (inverse && values.length) {
    const highest = Math.max(...values);
    const range = highest - Math.min(...values);
    // Keep the highest NET visible and give tied amounts equal slices.
    const minimumWeight = range === 0 ? 1 : range / values.length;
    weights = values.map((value) => highest - value + minimumWeight);
  }
  const total = weights.reduce((sum, weight) => sum + weight, 0);
  let offset = 0;

  return <Card variant="outlined" sx={{ minWidth: 0 }}>
    <CardContent>
      <Typography variant="h6" fontWeight={900} component="h2" sx={{ mb: 1.5 }}>{title}</Typography>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2.5} alignItems="center" sx={{ minHeight: 170 }}>
        <Box component="svg" viewBox="0 0 160 160" aria-hidden="true"
          sx={{ width: { xs: 140, md: 160 }, maxWidth: '100%', flexShrink: 0, color: 'text.secondary' }}>
          <circle cx="80" cy="80" r="58" fill="none" stroke="currentColor" strokeOpacity=".15" strokeWidth="34" />
          {coins.map((coin, index) => {
            const percent = weights[index] / total * 100;
            const start = offset;
            offset += percent;
            return <circle key={coin.symbol} cx="80" cy="80" r="58" pathLength="100" fill="none"
              stroke={colors[index]} strokeWidth="34" strokeDasharray={`${percent} ${100 - percent}`}
              strokeDashoffset={-start} transform="rotate(-90 80 80)">
              <title>{coin.symbol} · {reportSignedMoney(coin.net)} USDT</title>
            </circle>;
          })}
          <text x="80" y="77" textAnchor="middle" fill="currentColor" fontSize="14" fontWeight="700">NET</text>
          <text x="80" y="94" textAnchor="middle" fill="currentColor" fontSize="10">USDT</text>
        </Box>
        <Box sx={{ width: '100%', minWidth: 0 }}>
          {coins.length ? <CoinLegend coins={coins} colors={colors} />
            : <Typography variant="body2" color="text.secondary">{emptyText}</Typography>}
        </Box>
      </Stack>
    </CardContent>
  </Card>;
}

export default function CompletedCoinCharts({ ranking, loading, incomplete, hasAccounts, invalidDates }) {
  const emptyText = invalidDates ? 'Select a valid period.'
    : loading ? 'Loading history…'
    : !hasAccounts ? 'Select accounts.' : incomplete ? 'There are no confirmed results yet.' : '';
  return <Stack spacing={1}>
    <Typography variant="body2" color="text.secondary">
      NET by coin for selected accounts and period. All Grid types and Calculator trades are included. On the right, the lower the NET, the larger the sector.
    </Typography>
    {incomplete && hasAccounts && !invalidDates ? <Typography variant="caption" color="warning.main">
      Ranking based on confirmed data. Some history has not yet been loaded or reconciled.
    </Typography> : null}
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: 'minmax(0, 1fr)', md: 'repeat(2, minmax(0, 1fr))' }, gap: 2 }}>
      <CoinChart title="The most profitable coins" coins={ranking.top} colors={warmColors}
        emptyText={emptyText || 'There are no coins with a positive NET during this period.'} />
      <CoinChart title="Lowest NET" coins={ranking.bottom} colors={coolColors} inverse
        emptyText={emptyText || 'During this period there are no coins with non-zero NET.'} />
    </Box>
  </Stack>;
}
