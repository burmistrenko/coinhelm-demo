import { defaultHorzScaleBehavior, TickMarkType } from 'lightweight-charts';

// Only tick weighting uses wall-clock time. Candle timestamps remain real UTC instants,
// preserving ordering and crosshair lookup even across daylight-saving transitions.
export function localWallClockTime(time) {
  const date = new Date(Number(time) * 1000);
  return Number(time) - date.getTimezoneOffset() * 60;
}

export class LocalTimeScaleBehavior extends defaultHorzScaleBehavior() {
  fillWeightsForPoints(points, startIndex) {
    const localPoints = points.map((point) => ({
      ...point,
      time: this.convertHorzItemToInternal(localWallClockTime(point.originalTime)),
    }));
    super.fillWeightsForPoints(localPoints, startIndex);
    for (let i = startIndex; i < points.length; i += 1) {
      points[i].timeWeight = localPoints[i].timeWeight;
    }
  }
}

export function localTickLabel(time, type) {
  const options = type === TickMarkType.Year ? { year: 'numeric' }
    : type === TickMarkType.Month ? { month: 'short' }
      : type === TickMarkType.DayOfMonth ? { day: 'numeric', month: 'short' }
        : { hour: '2-digit', minute: '2-digit', ...(type === TickMarkType.TimeWithSeconds ? { second: '2-digit' } : {}) };
  return new Intl.DateTimeFormat('en-US', options).format(new Date(Number(time) * 1000));
}
