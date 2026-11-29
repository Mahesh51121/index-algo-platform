import { useMemo, useState } from "react";
import { Dir, Panel, PageHead } from "../components/Panel";
import { Q } from "../components/States";
import { useAllPaperPositions, useSignal, useSignals, useStrategies } from "../hooks/queries";
import { INSTRUMENTS, TIMEFRAMES } from "../types/api";
import { fmtDateTime, num } from "../utils/format";

export function Signals() {
  const [f, setF] = useState({ instrument: "", timeframe: "", source: "AGGREGATE", direction: "", start: "", actionable_only: true });
  const strategies = useStrategies();
  const query = { ...f, start: f.start ? new Date(`${f.start}T00:00:00+05:30`).toISOString() : undefined, limit: 300 };
  const signals = useSignals(query);
  const positions = useAllPaperPositions();
  const [selected, setSelected] = useState<number | null>(null);
  const detail = useSignal(selected);
  // Current trailing stop of the open paper position each signal created (if any).
  const trailing = useMemo(() => Object.fromEntries((positions.data ?? []).filter((p) => p.signal_id != null).map((p) => [p.signal_id, p.current_sl])), [positions.data]);
  const set = (k: string, v: string | boolean) => setF({ ...f, [k]: v });

  return (
    <>
      <PageHead title="Signals">Research signals with indicative levels from the shared risk engine. Entry reference is the signal candle's close; simulated fills happen on the next candle.</PageHead>
      <Panel title="Filters">
        <div className="toolbar">
          <label className="field">Index<select value={f.instrument} onChange={(e) => set("instrument", e.target.value)}><option value="">Both</option>{INSTRUMENTS.map((i) => <option key={i}>{i}</option>)}</select></label>
          <label className="field">Timeframe<select value={f.timeframe} onChange={(e) => set("timeframe", e.target.value)}><option value="">Any</option>{TIMEFRAMES.map((t) => <option key={t}>{t}</option>)}</select></label>
          <label className="field">Source<select value={f.source} onChange={(e) => set("source", e.target.value)}><option value="AGGREGATE">Combined research signal</option><option value="">Any</option>{strategies.data?.map((s) => <option key={s.id} value={s.id}>{s.id} {s.name}</option>)}</select></label>
          <label className="field">Direction<select value={f.direction} onChange={(e) => set("direction", e.target.value)}><option value="">Any</option><option value="LONG">Long</option><option value="SHORT">Short</option><option value="NEUTRAL">Neutral</option></select></label>
          <label className="field">From date<input type="date" value={f.start} onChange={(e) => set("start", e.target.value)} /></label>
          <label className="field" style={{ flexDirection: "row", alignItems: "center", gap: 6 }}><input type="checkbox" checked={f.actionable_only} onChange={(e) => set("actionable_only", e.target.checked)} />Buy and sell only</label>
        </div>
      </Panel>
      <div className="grid cols-2" style={{ marginTop: 16, gridTemplateColumns: "minmax(0, 3fr) minmax(0, 2fr)" }}>
        <Panel title="Signals" flush>
          <Q q={signals} what="signals" empty={(d) => d.length === 0}>
            {(list) => (
              <div className="table-wrap" style={{ maxHeight: 640 }}>
                <table className="data">
                  <thead><tr><th>Time (IST)</th><th>Index</th><th>Source</th><th>Action</th><th>Direction</th><th className="num">Entry ref</th><th className="num">Initial SL</th><th className="num">Trailing SL</th><th className="num">T1</th><th className="num">T2</th><th className="num">T3</th><th className="num">R:R</th><th className="num">Quality</th></tr></thead>
                  <tbody>{list.map((s) => {
                    const risk = s.initial_sl != null ? Math.abs(s.reference_price - s.initial_sl) : null;
                    const rr = risk && s.targets.length ? s.targets.map((t) => (Math.abs(t - s.reference_price) / risk).toFixed(1)).join("/") : "—";
                    return (
                      <tr key={s.id} className={`clickable ${selected === s.id ? "selected" : ""}`} onClick={() => setSelected(s.id)}>
                        <td>{fmtDateTime(s.time)}</td><td>{s.instrument} {s.timeframe}</td><td>{s.source === "AGGREGATE" ? "Combined" : s.source}</td>
                        <td><Dir d={s.action} /></td><td><Dir d={s.direction} /></td>
                        <td className="num">{num(s.reference_price)}</td><td className="num">{num(s.initial_sl)}</td><td className="num">{num(trailing[s.id])}</td>
                        <td className="num">{num(s.targets[0])}</td><td className="num">{num(s.targets[1])}</td><td className="num">{num(s.targets[2])}</td>
                        <td className="num">{rr}</td><td className="num">{s.quality_score ?? "—"}</td>
                      </tr>
                    );
                  })}</tbody>
                </table>
              </div>
            )}
          </Q>
        </Panel>
        <Panel title="Why this signal" hint={detail.data ? fmtDateTime(detail.data.time) : undefined}>
          {selected == null ? <p className="muted">Select a signal to see its explanation, conflicts and evidence.</p> : (
            <Q q={detail} what="signal">
              {(s) => (
                <div className="grid" style={{ gap: 12 }}>
                  <p><strong>{s.decision === "INDIVIDUAL" ? `${s.source} signal` : s.decision}</strong></p>
                  <ul className="reasons">{s.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
                  {s.conflicts.length > 0 && (<><h3>Conflicting evidence</h3><ul className="reasons">{s.conflicts.map((r, i) => <li key={i}>{r}</li>)}</ul></>)}
                  <p className="muted">{s.quality_note}</p>
                  {s.evidence && s.evidence.filter((e) => e.kind !== "summary").length > 0 && (
                    <table className="data">
                      <thead><tr><th>Evidence family</th><th>Source</th><th>Direction</th></tr></thead>
                      <tbody>{s.evidence.filter((e) => e.kind !== "summary").map((e, i) => <tr key={i}><td>{e.kind.replace("_", " ")}</td><td>{String(e.details.name ?? e.ref)}</td><td><Dir d={e.direction} /></td></tr>)}</tbody>
                    </table>
                  )}
                </div>
              )}
            </Q>
          )}
        </Panel>
      </div>
    </>
  );
}
