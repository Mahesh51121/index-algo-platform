import { useMemo, useState } from "react";
import { CandleChart, type Marker, type Overlay } from "../charts/CandleChart";
import { InstrumentTimeframe } from "../components/Selectors";
import { Panel, PageHead } from "../components/Panel";
import { ErrorState, Loading, Empty } from "../components/States";
import { useCandles, useCandlesticks, useIndicators, usePatterns } from "../hooks/queries";
import { useSession } from "../store/session";
import { fmtDateTime } from "../utils/format";

const OVERLAYS: Record<string, { label: string; build: (cols: Record<string, (number | null)[]>, times: string[]) => Overlay[] }> = {
  EMA_21: { label: "EMA 21", build: (c, t) => [line("EMA 21", "#3b3f8f", t, c.EMA_21)] },
  EMA_50: { label: "EMA 50", build: (c, t) => [line("EMA 50", "#9a6200", t, c.EMA_50)] },
  SMA_200: { label: "SMA 200", build: (c, t) => [line("SMA 200", "#52606d", t, c.SMA_200, true)] },
  VWAP: { label: "VWAP", build: (c, t) => [line("VWAP", "#7a3fa0", t, c.vwap)] },
  BOLLINGER: { label: "Bollinger", build: (c, t) => [line("BB upper", "#7b8794", t, c.upper, true), line("BB lower", "#7b8794", t, c.lower, true)] },
  SUPERTREND: { label: "Supertrend", build: (c, t) => [line("Supertrend", "#2f6fd6", t, c.supertrend)] },
};
const PANES: Record<string, { label: string; build: (cols: Record<string, (number | null)[]>, times: string[], pane: number) => Overlay[] }> = {
  RSI_14: { label: "RSI", build: (c, t, p) => [{ ...line("RSI 14", "#3b3f8f", t, c.RSI_14), pane: p }] },
  MACD_12_26_9: { label: "MACD", build: (c, t, p) => [{ ...line("MACD", "#1b2733", t, c.macd), pane: p }, { ...line("Signal", "#9a6200", t, c.signal), pane: p }, { name: "Histogram", color: "#7b8794", kind: "histogram", pane: p, data: t.map((x, i) => ({ time: x, value: c.histogram[i] })) }] },
  ATR_14: { label: "ATR", build: (c, t, p) => [{ ...line("ATR 14", "#b23a48", t, c.ATR_14), pane: p }] },
};

function line(name: string, color: string, times: string[], values: (number | null)[] | undefined, dashed = false): Overlay {
  return { name, color, dashed, data: times.map((time, i) => ({ time, value: values?.[i] ?? null })) };
}

export function Market() {
  const { instrument, timeframe } = useSession();
  const [on, setOn] = useState<string[]>(["EMA_21", "EMA_50", "SUPERTREND"]);
  const [panes, setPanes] = useState<string[]>(["RSI_14"]);
  const [showPatterns, setShowPatterns] = useState(true);
  const [showSticks, setShowSticks] = useState(true);
  const [replay, setReplay] = useState<number | null>(null);
  const candles = useCandles(instrument, timeframe, 1500);
  const names = [...on, ...panes];
  const ind = useIndicators(instrument, timeframe, names, 1500);
  const patterns = usePatterns({ instrument, timeframe, limit: 300 });
  const sticks = useCandlesticks(instrument, timeframe);

  const overlays = useMemo(() => {
    if (!ind.data) return [];
    const out: Overlay[] = [];
    const t = ind.data.times;
    on.forEach((n) => out.push(...OVERLAYS[n].build({ ...ind.data!.indicators[n]?.columns }, t)));
    panes.forEach((n, i) => out.push(...PANES[n].build({ ...ind.data!.indicators[n]?.columns }, t, i + 1)));
    return out;
  }, [ind.data, on, panes]);

  const first = candles.data?.candles[0]?.time;
  const { lines, markers } = useMemo(() => {
    const lines: { name: string; points: { time: string; price: number }[]; color: string }[] = [];
    const markers: Marker[] = [];
    // Only confirmed breakouts are drawn: a detected pattern alone is not evidence.
    if (showPatterns) for (const p of patterns.data ?? []) {
      if (!first || p.start_time < first || !p.breakout_time) continue;
      const color = p.direction === "SHORT" ? "#b23a48" : p.direction === "LONG" ? "#0e7c6b" : "#52606d";
      p.lines.forEach((l) => lines.push({ ...l, color }));
      if (p.breakout_time) markers.push({ time: p.breakout_time, position: p.direction === "SHORT" ? "aboveBar" : "belowBar", color, shape: p.direction === "SHORT" ? "arrowDown" : "arrowUp", text: p.pattern_name });
    }
    if (showSticks) for (const s of sticks.data ?? []) {
      if (!first || s.candle_time < first) continue;
      markers.push({ time: s.candle_time, position: s.direction === "LONG" ? "belowBar" : "aboveBar", color: s.direction === "LONG" ? "#0e7c6b" : "#b23a48", shape: "circle" });
    }
    return { lines, markers };
  }, [patterns.data, sticks.data, showPatterns, showSticks, first]);

  const list = candles.data?.candles ?? [];
  const until = replay != null && list.length ? list[Math.min(replay, list.length - 1)].time : null;
  const toggle = (arr: string[], set: (v: string[]) => void, k: string) => set(arr.includes(k) ? arr.filter((x) => x !== k) : [...arr, k]);

  return (
    <>
      <PageHead title="Market analysis" actions={<InstrumentTimeframe />}>
        Completed candles only. Times are IST. Pattern lines are drawn from detection data: solid boundaries, dashed necklines, arrows on confirmed breakouts.
      </PageHead>
      <Panel
        title={`${instrument === "NIFTY" ? "NIFTY 50" : "NIFTY Bank"}, ${timeframe} candles`}
        hint={candles.data?.sources.length ? `Data source: ${candles.data.sources.join(", ")}` : undefined}
      >
        <div className="toolbar" style={{ marginBottom: 12 }}>
          <div className="seg" role="group" aria-label="Overlays">
            {Object.entries(OVERLAYS).map(([k, v]) => <button key={k} type="button" aria-pressed={on.includes(k)} onClick={() => toggle(on, setOn, k)}>{v.label}</button>)}
          </div>
          <div className="seg" role="group" aria-label="Lower panes">
            {Object.entries(PANES).map(([k, v]) => <button key={k} type="button" aria-pressed={panes.includes(k)} onClick={() => toggle(panes, setPanes, k)}>{v.label}</button>)}
          </div>
          <div className="seg" role="group" aria-label="Detections">
            <button type="button" aria-pressed={showPatterns} onClick={() => setShowPatterns(!showPatterns)}>Chart patterns</button>
            <button type="button" aria-pressed={showSticks} onClick={() => setShowSticks(!showSticks)}>Candlesticks</button>
          </div>
        </div>
        {candles.isLoading ? <Loading what="candles" /> : candles.error ? <ErrorState error={candles.error} /> : !list.length ? (
          <Empty title="No candles stored for this selection">Import a CSV or sync from Kite on the Overview page.</Empty>
        ) : (
          <>
            <CandleChart candles={list} overlays={overlays} lines={lines} markers={markers} daily={timeframe === "1d"} height={480 + panes.length * 110} until={until} initialBars={300} />
            <p className="muted" style={{ fontSize: 12, marginTop: 6 }}>Arrows mark confirmed chart-pattern breakouts. Dots mark candlestick patterns (green bullish, red bearish); see the Patterns page for names and evidence. Scroll or drag to move through history.</p>
            <div className="toolbar" style={{ marginTop: 12 }}>
              <label className="field" style={{ flex: 1, minWidth: 220 }}>
                Historical replay {until ? `— showing up to ${fmtDateTime(until)}` : "— off (all candles)"}
                <input type="range" min={50} max={list.length - 1} value={replay ?? list.length - 1} onChange={(e) => setReplay(Number(e.target.value))} aria-label="Replay position" />
              </label>
              <button className="btn quiet" type="button" onClick={() => setReplay((r) => Math.min((r ?? list.length - 1) + 1, list.length - 1))}>Next candle</button>
              <button className="btn quiet" type="button" onClick={() => setReplay(null)}>Show all</button>
            </div>
          </>
        )}
      </Panel>
    </>
  );
}
