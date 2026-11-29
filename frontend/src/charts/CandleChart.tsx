import { useEffect, useRef } from "react";
import {
  CandlestickSeries, ColorType, createChart, createSeriesMarkers, CrosshairMode, HistogramSeries, LineSeries, LineStyle, TickMarkType,
  type IChartApi, type SeriesMarker, type Time, type UTCTimestamp,
} from "lightweight-charts";
import type { Candle, PatternLine } from "../types/api";
import { istTick, istTime, toSec } from "../utils/format";

export interface Overlay { name: string; color: string; data: { time: string; value: number | null }[]; pane?: number; kind?: "line" | "histogram"; dashed?: boolean; }
export interface Marker { time: string; position: "aboveBar" | "belowBar"; color: string; shape: "arrowUp" | "arrowDown" | "circle" | "square"; text?: string; }

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || "#888";
}

/** TradingView Lightweight Charts: candles, overlays, extra panes (RSI/MACD/ATR),
 * pattern boundary/neckline segments and markers. `until` replays history up to a time. */
export function CandleChart({ candles, overlays = [], lines = [], markers = [], height = 460, daily = false, until, initialBars }: {
  candles: Candle[]; overlays?: Overlay[]; lines?: (PatternLine & { color?: string })[]; markers?: Marker[];
  height?: number; daily?: boolean; until?: string | null; initialBars?: number;
}) {
  const host = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);

  useEffect(() => {
    if (!host.current) return;
    const cutoff = until ? toSec(until) : Infinity;
    const visible = (iso: string) => toSec(iso) <= cutoff;
    const chart = createChart(host.current, {
      height,
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: css("--panel") }, textColor: css("--ink-soft"), fontFamily: "'IBM Plex Sans', system-ui, sans-serif", fontSize: 11, panes: { separatorColor: css("--rule") } },
      grid: { vertLines: { color: css("--rule-soft") }, horzLines: { color: css("--rule-soft") } },
      rightPriceScale: { borderColor: css("--rule") },
      timeScale: { borderColor: css("--rule"), timeVisible: !daily, tickMarkFormatter: (t: Time, kind: TickMarkType) => istTick(t as number, daily || kind < TickMarkType.Time) },
      localization: { timeFormatter: (t: Time) => istTime(t as number), locale: "en-IN" },
      crosshair: { mode: CrosshairMode.Normal },
    });
    chartRef.current = chart;
    const series = chart.addSeries(CandlestickSeries, {
      upColor: css("--long"), downColor: css("--short"), borderVisible: false,
      wickUpColor: css("--long"), wickDownColor: css("--short"),
    });
    series.setData(candles.filter((c) => visible(c.time)).map((c) => ({ time: toSec(c.time) as UTCTimestamp, open: c.open, high: c.high, low: c.low, close: c.close })));
    for (const o of overlays) {
      const pts = o.data.filter((p) => p.value != null && visible(p.time)).map((p) => ({ time: toSec(p.time) as UTCTimestamp, value: p.value as number }));
      const s = o.kind === "histogram"
        ? chart.addSeries(HistogramSeries, { color: o.color, priceLineVisible: false, lastValueVisible: false, title: o.name }, o.pane ?? 0)
        : chart.addSeries(LineSeries, { color: o.color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, title: o.name, lineStyle: o.dashed ? LineStyle.Dashed : LineStyle.Solid, crosshairMarkerVisible: false }, o.pane ?? 0);
      s.setData(pts);
    }
    for (const l of lines) {
      const pts = l.points.filter((p) => visible(p.time)).map((p) => ({ time: toSec(p.time) as UTCTimestamp, value: p.price }));
      const unique = pts.filter((p, i) => i === 0 || p.time > pts[i - 1].time);
      if (unique.length < 2) continue;
      const s = chart.addSeries(LineSeries, { color: l.color ?? css("--ink"), lineWidth: 2, priceLineVisible: false, lastValueVisible: false, lineStyle: l.name === "neckline" ? LineStyle.Dashed : LineStyle.Solid, crosshairMarkerVisible: false });
      s.setData(unique);
    }
    const ms: SeriesMarker<Time>[] = markers.filter((m) => visible(m.time)).map((m) => ({ ...m, time: toSec(m.time) as UTCTimestamp })).sort((a, b) => (a.time as number) - (b.time as number));
    createSeriesMarkers(series, ms);
    const panes = chart.panes();
    panes.forEach((p, i) => { if (i > 0) p.setHeight(110); });
    const shown = candles.filter((c) => visible(c.time)).length;
    if (initialBars && shown > initialBars) chart.timeScale().setVisibleLogicalRange({ from: shown - initialBars, to: shown + 3 });
    else chart.timeScale().fitContent();
    return () => { chart.remove(); chartRef.current = null; };
  }, [candles, overlays, lines, markers, height, daily, until, initialBars]);

  return <div ref={host} style={{ width: "100%", height }} aria-label="Price chart" role="img" />;
}
