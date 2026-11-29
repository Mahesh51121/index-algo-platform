import { Fragment, useMemo, useState } from "react";
import { CandleChart } from "../charts/CandleChart";
import { InstrumentTimeframe } from "../components/Selectors";
import { Dir, Panel, PageHead } from "../components/Panel";
import { Q } from "../components/States";
import { useAction, useCandles, useCandlesticks, usePatternCatalogue, usePatterns, usePatternStats } from "../hooks/queries";
import { api, ApiError } from "../services/api";
import { useSession } from "../store/session";
import type { Pattern } from "../types/api";
import { fmtDateTime, num, pct } from "../utils/format";

const STATUSES = ["", "DETECTED", "FORMING", "COMPLETED", "BREAKOUT_CONFIRMED", "INVALIDATED", "EXPIRED"];
const statusLabel = (s: string) => s.charAt(0) + s.slice(1).toLowerCase().replaceAll("_", " ");

export function Patterns() {
  const { instrument, timeframe, role } = useSession();
  const [patternId, setPatternId] = useState("");
  const [status, setStatus] = useState("");
  const [picked, setPicked] = useState<Pattern | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const catalogue = usePatternCatalogue();
  const stats = usePatternStats(instrument);
  const detected = usePatterns({ instrument, timeframe, pattern_id: patternId || undefined, status: status || undefined, limit: 500 });
  const sticks = useCandlesticks(instrument, timeframe);
  const detect = useAction(() => api<{ patterns: number; candlesticks: number }>("/patterns/detect", { method: "POST", body: { instrument, timeframe, persist_last: 1 } }), [["patterns"], ["pattern-stats"], ["candlesticks"]]);
  const statsById = useMemo(() => Object.fromEntries((stats.data ?? []).map((s) => [s.pattern_id, s])), [stats.data]);

  return (
    <>
      <PageHead title="Pattern recognition" actions={<><InstrumentTimeframe /><button className="btn" disabled={role !== "operator" || detect.isPending} onClick={() => detect.mutate(undefined, { onSuccess: (r) => setMsg(`Scan complete: ${r.patterns} chart patterns and ${r.candlesticks} candlestick detections on record.`), onError: (e) => setMsg(e instanceof ApiError ? e.message : "Scan failed") })}>Scan stored candles</button></>}>
        A detected pattern is not a trade signal. Only a breakout confirmed by a completed candle counts as evidence.
      </PageHead>
      {msg && <p className="notice" role="status">{msg}</p>}
      <div className="grid cols-2">
        <Panel title="Chart patterns" hint="20 detectors" flush>
          <Q q={catalogue} what="catalogue">
            {(c) => (
              <div className="table-wrap">
                <table className="data">
                  <thead><tr><th>ID</th><th>Pattern</th><th className="num">Detected</th><th className="num">Breakouts</th><th className="num">Breakout rate</th><th className="num">Avg quality</th></tr></thead>
                  <tbody>{c.chart_patterns.map((p) => {
                    const s = statsById[p.id];
                    return (
                      <tr key={p.id} className={`clickable ${patternId === p.id ? "selected" : ""}`} onClick={() => setPatternId(patternId === p.id ? "" : p.id)}>
                        <td>{p.id}</td><td>{p.name}</td><td className="num">{s?.detected ?? 0}</td><td className="num">{s?.breakouts ?? 0}</td><td className="num">{pct(s?.breakout_rate)}</td><td className="num">{num(s?.average_quality, 0)}</td>
                      </tr>
                    );
                  })}</tbody>
                </table>
              </div>
            )}
          </Q>
        </Panel>
        <Panel title="Candlestick patterns" hint="12 detectors" flush>
          <Q q={catalogue} what="catalogue">
            {(c) => {
              const counts = (sticks.data ?? []).reduce<Record<string, number>>((a, s) => ({ ...a, [s.name]: (a[s.name] ?? 0) + 1 }), {});
              return (
                <table className="data">
                  <thead><tr><th>Pattern</th><th>Direction</th><th className="num">Detections ({instrument} {timeframe})</th></tr></thead>
                  <tbody>{c.candlesticks.map((s) => <tr key={s.name}><td>{s.name.replaceAll("_", " ")}</td><td><Dir d={s.direction} /></td><td className="num">{counts[s.name] ?? 0}</td></tr>)}</tbody>
                </table>
              );
            }}
          </Q>
        </Panel>
      </div>
      <div className="grid cols-2" style={{ marginTop: 16 }}>
        <Panel title="Detections" hint={patternId ? `Filtered to ${patternId}` : "All patterns"} actions={
          <select aria-label="Status filter" value={status} onChange={(e) => setStatus(e.target.value)}>{STATUSES.map((s) => <option key={s} value={s}>{s ? statusLabel(s) : "Any status"}</option>)}</select>
        } flush>
          <Q q={detected} what="detections" empty={(d) => d.length === 0}>
            {(list) => (
              <div className="table-wrap">
                <table className="data">
                  <thead><tr><th>Pattern</th><th>Status</th><th>Direction</th><th>Detected</th><th>Breakout</th><th className="num">Neckline</th><th className="num">Invalidation</th></tr></thead>
                  <tbody>{list.map((p) => (
                    <tr key={p.id} className={`clickable ${picked?.id === p.id ? "selected" : ""}`} onClick={() => setPicked(p)}>
                      <td>{p.pattern_name}</td><td>{statusLabel(p.status)}</td><td><Dir d={p.direction} /></td><td>{fmtDateTime(p.detection_time)}</td><td>{fmtDateTime(p.breakout_time)}</td><td className="num">{num(p.neckline)}</td><td className="num">{num(p.invalidation_price)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </Q>
        </Panel>
        {picked ? <PatternDetail p={picked} /> : <Panel title="Pattern detail"><p className="muted">Select a detection to see its geometry, lifecycle and evidence.</p></Panel>}
      </div>
    </>
  );
}

function PatternDetail({ p }: { p: Pattern }) {
  const { instrument, timeframe } = useSession();
  const candles = useCandles(instrument, timeframe, 5000);
  const window = useMemo(() => {
    const list = candles.data?.candles ?? [];
    const from = list.findIndex((c) => c.time >= p.start_time);
    const endTime = p.lifecycle[p.lifecycle.length - 1]?.time ?? p.detection_time;
    const to = list.findIndex((c) => c.time > endTime);
    return list.slice(Math.max(0, from - 30), to < 0 ? undefined : to + 20);
  }, [candles.data, p]);
  const color = p.direction === "SHORT" ? "#b23a48" : "#0e7c6b";
  const markers = p.breakout_time ? [{ time: p.breakout_time, position: p.direction === "SHORT" ? "aboveBar" as const : "belowBar" as const, color, shape: p.direction === "SHORT" ? "arrowDown" as const : "arrowUp" as const, text: "Breakout" }] : [];
  const evidence = Object.entries(p.evidence).filter(([k]) => !["pivots", "quality_components", "breakout_volume"].includes(k));
  return (
    <Panel title={p.pattern_name} hint={`Quality ${num(p.quality_score, 0)} of 100 (not a probability)`}>
      {window.length > 0 && <CandleChart candles={window} lines={p.lines.map((l) => ({ ...l, color }))} markers={markers} height={280} daily={timeframe === "1d"} />}
      <dl style={{ display: "grid", gridTemplateColumns: "150px 1fr", gap: "4px 12px", margin: "12px 0" }}>
        <dt className="muted">Boundaries</dt><dd style={{ margin: 0 }}>{num(p.boundary_low)} to {num(p.boundary_high)}</dd>
        <dt className="muted">Neckline</dt><dd style={{ margin: 0 }}>{num(p.neckline)}</dd>
        <dt className="muted">Invalidation price</dt><dd style={{ margin: 0 }}>{num(p.invalidation_price)}</dd>
        <dt className="muted">Started</dt><dd style={{ margin: 0 }}>{fmtDateTime(p.start_time)}</dd>
        <dt className="muted">Completed</dt><dd style={{ margin: 0 }}>{fmtDateTime(p.completion_time)}</dd>
        {evidence.map(([k, v]) => <Fragment key={k}><dt className="muted">{k.replaceAll("_", " ")}</dt><dd style={{ margin: 0 }}>{String(v)}</dd></Fragment>)}
      </dl>
      <h3>Lifecycle</h3>
      <ul className="timeline">{p.lifecycle.map((l, i) => <li key={i}><span>{fmtDateTime(l.time)}</span><span>{statusLabel(l.status)}</span><span className="muted">{l.reason ?? ""}</span></li>)}</ul>
    </Panel>
  );
}
