import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { currentLocale } from '../../../i18n/index.js';
import { Box, Stack, Typography } from '@mui/material';
import { createChartEx, CrosshairMode, LineSeries, LineStyle } from 'lightweight-charts';
import { coinName, percentText, priceText } from '../marketComparison';
import { LocalTimeScaleBehavior, localTickLabel } from '../marketTimeScale';

export default function MarketComparisonChart({ series, height = 560, candleNote }) {
  const { i18n } = useTranslation();
  const host = useRef(null);
  const chart = useRef(null);
  const lines = useRef([]);
  const [cursor, setCursor] = useState(null);

  useEffect(() => {
    if (!host.current) return undefined;
    const instance = createChartEx(host.current, new LocalTimeScaleBehavior(), {
      autoSize: true,
      layout: { background: { color: 'transparent' }, textColor: 'rgba(226,232,240,.72)' },
      grid: { vertLines: { color: 'rgba(148,163,184,.07)' }, horzLines: { color: 'rgba(148,163,184,.07)' } },
      rightPriceScale: { borderColor: 'rgba(148,163,184,.18)', scaleMargins: { top: .12, bottom: .12 } },
      timeScale: { borderColor: 'rgba(148,163,184,.18)', timeVisible: true, secondsVisible: false, tickMarkFormatter: localTickLabel },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: 'rgba(226,232,240,.34)', style: LineStyle.Dashed },
        horzLine: { color: 'rgba(226,232,240,.22)', style: LineStyle.Dashed },
      },
      localization: {
        locale: 'en-US',
        priceFormatter: percentText,
        timeFormatter: (time) => new Date(Number(time) * 1000).toLocaleString('en-US'),
      },
    });
    instance.subscribeCrosshairMove((params) => setCursor(params?.time || null));
    chart.current = instance;
    return () => { instance.remove(); chart.current = null; lines.current = []; };
  }, []);

  useEffect(() => {
    if (!chart.current) return;
    lines.current.forEach((line) => chart.current.removeSeries(line));
    lines.current = series.map((item, index) => {
      const line = chart.current.addSeries(LineSeries, {
        color: item.color, lineWidth: index ? 2 : 3,
        lastValueVisible: true, priceLineVisible: false,
        priceFormat: { type: 'custom', formatter: percentText },
      });
      line.setData(item.points.map(({ time, value }) => ({ time, value })));
      return line;
    });
    lines.current[0]?.createPriceLine({
      price: 0, color: 'rgba(226,232,240,.34)', lineStyle: LineStyle.Dashed,
      axisLabelVisible: true, title: '0%',
    });
    chart.current.timeScale().fitContent();
  }, [series]);

  useEffect(() => { chart.current?.applyOptions({ localization: { locale: currentLocale() } }); }, [i18n.language]);

  const values = cursor ? series.map((item) => {
    const point = item.points.find((row) => row.time === cursor);
    return point ? { item, point } : null;
  }).filter(Boolean) : [];

  return <Box sx={{ position: 'relative' }}>
    <Box sx={{ position: 'absolute', zIndex: 2, top: 8, left: 10, right: 70, pointerEvents: 'none' }}>
      <Stack direction="row" spacing={2} justifyContent="space-between" alignItems="flex-start"><Box sx={{ minWidth: 0 }}>
      {values.length ? <Stack direction="row" spacing={1.5} useFlexGap flexWrap="wrap">
        <Typography variant="caption" color="text.secondary">{new Date(Number(cursor) * 1000).toLocaleString('en-US')}</Typography>
        {values.map(({ item, point }) => <Typography key={item.symbol} variant="caption" sx={{ color: item.color, fontWeight: 800 }}>
          {coinName(item.symbol)} {percentText(point.value)} · ${priceText(point.price)}
        </Typography>)}
      </Stack> : <Typography variant="caption" color="text.secondary">Hover over the chart to see price and change</Typography>}
      </Box>{candleNote ? <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>{candleNote}</Typography> : null}</Stack>
    </Box>
    <Box ref={host} sx={{ width: '100%', height, minHeight: 320 }} />
  </Box>;
}
