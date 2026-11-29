import { useEffect, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { InstrumentTimeframe } from "../components/Selectors";
import { Dir, Panel, PageHead } from "../components/Panel";
import { Q } from "../components/States";
import { useAction, useBacktest, useBacktests, useSignals, useStrategies } from "../hooks/queries";
import { api, ApiError } from "../services/api";
import { useSession } from "../store/session";
import type { Strategy } from "../types/api";
import { fmtDateTime, num, pct, rupees, signClass } from "../utils/format";

export function Strategies() {
  const { instrument, timeframe, role } = useSession();
  const strategies = useStrategies();
  const [selected, setSelected] = useState("STR-01");
  const backtests = useBacktests();
  const done = backtests.data?.filter((b) => b.status === "COMPLETED" && b.kind !== "validation") ?? [];
  const latest = done.find((b) => b.instrument === instrument && b.timeframe === timeframe) ?? done[0];
  const detail = useBacktest(latest?.job_id ?? null);
  const enabledFor = (s: Strategy) => s.configs.find((c) => c.instrument === instrument && c.timeframe === timeframe)?.enabled ?? true;
  const toggle = useAction((s: Strategy) => api(`/strategies/${s.id}/config`, { method: "PATCH", body: { instrument, timeframe, enabled: !enabledFor(s), params: s.configs.find((c) => c.instrument === instrument && c.timeframe === timeframe)?.params ?? {} } }), [["strategies"]]);
  const comparison = useMemo(() => Object.entries(detail.data?.breakdown ?? {}).filter(([k]) => k.startsWith("STR-")).map(([k, m]) => ({ id: k, net: m.net_pnl ?? 0, trades: m.total_trades ?? 0, win: m.win_rate, pf: m.profit_factor })), [detail.data]);

  return (
    <>
      <PageHead title="Strategies" actions={<InstrumentTimeframe />}>
        Sixteen independent strategies. Enabling or configuring one applies to the selected index and timeframe, and every change is versioned.
      </PageHead>
      <div className="grid cols-2">
        <Panel title="All strategies" hint={`${instrument} ${timeframe}`} flush>
          <Q q={strategies} what="strategies">
            {(list) => (
              <div className="table-wrap" style={{ maxHeight: 640 }}>
                <table className="data">
                  <thead><tr><th>ID</th><th>Strategy</th><th>Family</th><th className="num">Warm-up</th><th>Enabled</th></tr></thead>
                  <tbody>{list.map((s) => (
                    <tr key={s.id} className={`clickable ${selected === s.id ? "selected" : ""}`} onClick={() => setSelected(s.id)}>
                      <td>{s.id}</td>
                      <td>{s.name}{s.requires_volume && <span className="chip" style={{ marginLeft: 6 }} title="Indices have no traded volume">needs volume</span>}</td>
                      <td>{s.family.replace("_", " ")}</td>
                      <td className="num">{s.warmup_bars}</td>
                      <td onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" aria-label={`Enable ${s.name}`} checked={enabledFor(s)} disabled={role !== "operator" || toggle.isPending} onChange={() => toggle.mutate(s)} />
                      </td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </Q>
        </Panel>
        {strategies.data && <StrategyDetail key={`${selected}-${instrument}-${timeframe}`} s={strategies.data.find((x) => x.id === selected)!} />}
      </div>
      <div className="grid" style={{ marginTop: 16 }}>
        <Panel title="Strategy comparison" hint={latest ? `Backtest ${latest.instrument} ${latest.timeframe}, ${fmtDateTime(latest.finished_at)}: each strategy run alone through the same risk and cost model` : "Run a backtest to compare strategies"}>
          {comparison.length ? (
            <>
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={comparison} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
                  <CartesianGrid stroke="var(--rule-soft)" vertical={false} />
                  <XAxis dataKey="id" stroke="var(--ink-faint)" fontSize={11} />
                  <YAxis tickFormatter={(v) => rupees(v)} stroke="var(--ink-faint)" fontSize={11} width={86} />
                  <Tooltip formatter={(v: number) => rupees(v)} contentStyle={{ background: "var(--panel)", border: "1px solid var(--rule)" }} />
                  <Bar dataKey="net" name="Net P&L" isAnimationActive={false}>{comparison.map((c) => <Cell key={c.id} fill={c.net >= 0 ? "var(--long)" : "var(--short)"} />)}</Bar>
                </BarChart>
              </ResponsiveContainer>
              <table className="data" style={{ marginTop: 8 }}>
                <thead><tr><th>Strategy</th><th className="num">Trades</th><th className="num">Win rate</th><th className="num">Profit factor</th><th className="num">Net P&L</th></tr></thead>
                <tbody>{comparison.map((c) => <tr key={c.id}><td>{c.id}</td><td className="num">{c.trades}</td><td className="num">{pct(c.win)}</td><td className="num">{num(c.pf)}</td><td className={`num ${signClass(c.net)}`}>{rupees(c.net)}</td></tr>)}</tbody>
              </table>
            </>
          ) : <p className="muted">No per-strategy results yet.</p>}
        </Panel>
      </div>
    </>
  );
}

function StrategyDetail({ s }: { s: Strategy }) {
  const { instrument, timeframe, role } = useSession();
  const stored = s.configs.find((c) => c.instrument === instrument && c.timeframe === timeframe)?.params ?? {};
  const [params, setParams] = useState<Record<string, unknown>>({ ...s.params, ...stored });
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => setMsg(null), [s.id]);
  const signals = useSignals({ source: s.id, instrument, timeframe, limit: 20 });
  const save = useAction(() => api<{ version: number }>(`/strategies/${s.id}/config`, { method: "PATCH", body: { instrument, timeframe, enabled: true, params } }), [["strategies"]]);
  const evaluate = useAction(() => api<{ action: string; reasons: string[] }>(`/strategies/${s.id}/evaluate`, { method: "POST", body: { instrument, timeframe } }), [["signals"]]);

  return (
    <Panel title={`${s.id} ${s.name}`} hint={s.family.replace("_", " ")}>
      <div className="grid" style={{ gap: 12 }}>
        <p>{s.description}</p>
        <dl style={{ margin: 0, display: "grid", gridTemplateColumns: "110px 1fr", gap: "4px 12px" }}>
          <dt className="muted">Entry</dt><dd style={{ margin: 0 }}>{s.entry_rules}</dd>
          <dt className="muted">Exit</dt><dd style={{ margin: 0 }}>{s.exit_rules}</dd>
          <dt className="muted">Stop-loss</dt><dd style={{ margin: 0 }}>{s.stop_logic}</dd>
          <dt className="muted">Timeframes</dt><dd style={{ margin: 0 }}>{s.timeframes.join(", ")}</dd>
        </dl>
        <form onSubmit={(e) => { e.preventDefault(); save.mutate(undefined, { onSuccess: (r) => setMsg(`Saved as version ${r.version}.`), onError: (err) => setMsg(err instanceof ApiError ? err.message : "Save failed") }); }}>
          <div className="toolbar">
            {Object.entries(s.params).map(([k, v]) => (
              <label key={k} className="field">{k.replaceAll("_", " ")}
                {typeof v === "boolean"
                  ? <select value={String(params[k])} onChange={(e) => setParams({ ...params, [k]: e.target.value === "true" })}><option value="true">yes</option><option value="false">no</option></select>
                  : typeof v === "number"
                    ? <input type="number" step={Number.isInteger(v) ? 1 : 0.1} value={String(params[k])} onChange={(e) => setParams({ ...params, [k]: Number.isInteger(v) ? parseInt(e.target.value) : parseFloat(e.target.value) })} />
                    : <input value={String(params[k])} onChange={(e) => setParams({ ...params, [k]: e.target.value })} />}
              </label>
            ))}
          </div>
          <div className="toolbar" style={{ marginTop: 10 }}>
            <button className="btn" type="submit" disabled={role !== "operator" || save.isPending}>Save parameters</button>
            <button className="btn quiet" type="button" disabled={role !== "operator" || evaluate.isPending} onClick={() => evaluate.mutate(undefined, { onSuccess: (r) => setMsg(`Latest candle: ${r.action}. ${r.reasons.join(" ")}`), onError: (err) => setMsg(err instanceof ApiError ? err.message : "Evaluation failed") })}>Evaluate latest candle</button>
          </div>
          {msg && <p className="muted" role="status" style={{ marginTop: 8 }}>{msg}</p>}
        </form>
        <h3>Recent signals from this strategy</h3>
        <Q q={signals} what="signals" empty={(d) => d.length === 0}>
          {(d) => (
            <table className="data">
              <thead><tr><th>Time (IST)</th><th>Signal</th><th className="num">Price</th><th>Why</th></tr></thead>
              <tbody>{d.map((x) => <tr key={x.id}><td>{fmtDateTime(x.time)}</td><td><Dir d={x.action} /></td><td className="num">{num(x.reference_price)}</td><td>{x.reasons[0]}</td></tr>)}</tbody>
            </table>
          )}
        </Q>
      </div>
    </Panel>
  );
}
