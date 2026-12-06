import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { currentLocale } from '../../../i18n/index.js';
import { Box, Stack, Tooltip, Typography } from '@mui/material';
import { alpha, useTheme } from '@mui/material/styles';
import {
  CandlestickSeries, createChartEx, CrosshairMode, HistogramSeries, LineStyle,
} from 'lightweight-charts';
import { percentText, priceText } from '../marketComparison';
import { LocalTimeScaleBehavior, localTickLabel } from '../marketTimeScale';

function candlePriceFormat(candles) {
  let precision = 2;
  candles.forEach((row) => {
    [row.open, row.high, row.low, row.close].forEach((value) => {
      const price = Number(value);
      if (!Number.isFinite(price) || price <= 0) return;
      const [mantissa, exponent = '0'] = Number(price.toPrecision(12)).toString().split('e');
      const decimals = (mantissa.split('.')[1]?.length || 0) - Number(exponent);
      precision = Math.max(precision, Math.min(12, decimals));
    });
  });
  return { type: 'price', precision, minMove: 10 ** -precision };
}

function candleDetails(candle) {
  if (!candle) return null;
  const open = Number(candle.open);
  const close = Number(candle.close);
  return {
    ...candle,
    changePct: open > 0 ? (close / open - 1) * 100 : 0,
    growing: close >= open,
  };
}

function MovementArrow({ down = false }) {
  return <Box component="svg" viewBox="0 0 16 16" aria-hidden="true" sx={{ width: 16, height: 16, flexShrink: 0, transform: down ? 'scaleY(-1)' : undefined }}>
    <path d="M2 13C8 13 7 3 14 3M10 3h4v4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </Box>;
}

export default function MarketCandlestickChart({ candles = [], height = 560, candleNote, maxDrawdownPct, maxRisePct }) {
  const { i18n } = useTranslation();
  const theme = useTheme();
  const upColor = theme.palette.success.main;
  const downColor = theme.palette.error.main;
  const host = useRef(null);
  const chart = useRef(null);
  const candleSeries = useRef(null);
  const volumeSeries = useRef(null);
  const [hoveredTime, setHoveredTime] = useState(null);

  useEffect(() => {
    if (!host.current) return undefined;
    const instance = createChartEx(host.current, new LocalTimeScaleBehavior(), {
      autoSize: true,
      layout: { background: { color: 'transparent' }, textColor: 'rgba(226,232,240,.72)' },
      grid: { vertLines: { color: 'rgba(148,163,184,.07)' }, horzLines: { color: 'rgba(148,163,184,.07)' } },
      rightPriceScale: { borderColor: 'rgba(148,163,184,.18)', scaleMargins: { top: .1, bottom: .2 } },
      timeScale: {
        borderColor: 'rgba(148,163,184,.18)', timeVisible: true, secondsVisible: false,
        tickMarkFormatter: localTickLabel,
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: 'rgba(226,232,240,.34)', style: LineStyle.Dashed },
        horzLine: { color: 'rgba(226,232,240,.22)', style: LineStyle.Dashed },
      },
      localization: {
        locale: 'en-US',
        timeFormatter: (time) => new Date(Number(time) * 1000).toLocaleString('en-US'),
      },
    });
    const price = instance.addSeries(CandlestickSeries, {
      upColor: '#00d9b8', downColor: '#ff5c7c',
      borderUpColor: '#00d9b8', borderDownColor: '#ff5c7c',
      wickUpColor: '#00d9b8', wickDownColor: '#ff5c7c',
    });
    const volume = instance.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' }, priceScaleId: 'volume',
    });
    instance.priceScale('volume').applyOptions({ scaleMargins: { top: .82, bottom: 0 }, visible: false });
    instance.subscribeCrosshairMove((params) => setHoveredTime(params?.time || null));
    chart.current = instance;
    candleSeries.current = price;
    volumeSeries.current = volume;
    return () => {
      instance.remove();
      chart.current = null;
      candleSeries.current = null;
      volumeSeries.current = null;
    };
  }, []);

  useEffect(() => {
    if (!candleSeries.current || !volumeSeries.current) return;
    candleSeries.current.applyOptions({ upColor, downColor, borderUpColor: upColor, borderDownColor: downColor, wickUpColor: upColor, wickDownColor: downColor });
    candleSeries.current.applyOptions({ priceFormat: candlePriceFormat(candles) });
    candleSeries.current.setData(candles.map(({ time, open, high, low, close }) => ({
      time, open, high, low, close,
    })));
    volumeSeries.current.setData(candles.map(({ time, open, close, volume }) => ({
      time,
      value: volume,
      color: alpha(close >= open ? upColor : downColor, .32),
    })));
    setHoveredTime(null);
    chart.current?.timeScale().fitContent();
  }, [candles, upColor, downColor]);

  useEffect(() => { chart.current?.applyOptions({ localization: { locale: currentLocale() } }); }, [i18n.language]);

  const details = candleDetails(
    (hoveredTime ? candles.find((row) => row.time === hoveredTime) : null) || candles.at(-1),
  );
  return <Box sx={{ position: 'relative' }}>
    <Box sx={{ position: 'absolute', zIndex: 2, top: 8, left: 10, right: 70, pointerEvents: 'none' }}>
      <Stack direction="row" spacing={2} justifyContent="space-between" alignItems="flex-start"><Box sx={{ minWidth: 0 }}>
      {details ? <Stack direction="row" spacing={1.25} useFlexGap flexWrap="wrap">
        <Typography variant="caption" color="text.secondary">{new Date(Number(details.time) * 1000).toLocaleString('en-US')}</Typography>
        <Typography variant="caption">Open <b>{priceText(details.open)}</b></Typography>
        <Typography variant="caption">Max. <b>{priceText(details.high)}</b></Typography>
        <Typography variant="caption">Min. <b>{priceText(details.low)}</b></Typography>
        <Typography variant="caption">Close <b>{priceText(details.close)}</b></Typography>
        <Typography variant="caption" fontWeight={900} color={details.growing ? 'success.main' : 'error.main'}>{percentText(details.changePct)}</Typography>
        <Typography variant="caption" color="text.secondary">Quantity {Number(details.volume || 0).toLocaleString('en-US', { maximumFractionDigits: 2 })}</Typography>
        {Number.isFinite(maxDrawdownPct) ? <Tooltip title="Maximum drawdown at candle closing prices for the selected period">
          <Typography variant="caption" color="error.main" aria-label={`Maximum drawdown: ${percentText(maxDrawdownPct)}`} sx={{ display: 'inline-flex', alignItems: 'center', gap: .5, pointerEvents: 'auto', whiteSpace: 'nowrap' }}>
            <MovementArrow down /><b>{percentText(maxDrawdownPct)}</b>
          </Typography>
        </Tooltip> : null}
        {Number.isFinite(maxRisePct) ? <Tooltip title="Maximum rise in closing prices of candles for the selected period">
          <Typography variant="caption" color="success.main" aria-label={`Maximum rise: ${percentText(maxRisePct)}`} sx={{ display: 'inline-flex', alignItems: 'center', gap: .5, pointerEvents: 'auto', whiteSpace: 'nowrap' }}>
            <MovementArrow /><b>{percentText(maxRisePct)}</b>
          </Typography>
        </Tooltip> : null}
      </Stack> : <Typography variant="caption" color="text.secondary">There are no candles for the selected period</Typography>}
      </Box>{candleNote ? <Typography variant="caption" color="text.secondary" sx={{ flexShrink: 0 }}>{candleNote}</Typography> : null}</Stack>
    </Box>
    <Box ref={host} sx={{ width: '100%', height, minHeight: 320 }} />
  </Box>;
}
