import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { CandleChart, type Marker } from "../charts/CandleChart";
import { DrawdownCurve, EquityCurve } from "../charts/Curves";
import { Dir, Panel, PageHead, Stat } from "../components/Panel";
import { Q } from "../components/States";
import { useBacktest, useBacktestEquity, useBacktestOptions,useBacktestEvents, useBacktests, useBacktestTrades, useCandles, usePatternCatalogue, useStrategies } from "../hooks/queries";
import { useStream } from "../hooks/useStream";
import { api, ApiError } from "../services/api";
import { useSession } from "../store/session";
import { INSTRUMENTS, TIMEFRAMES, type BacktestTrade, type Metrics, type ValidationReport } from "../types/api";
import { fmtDateTime, num, pct, rupees, signClass } from "../utils/format";

export function MetricsGrid({ m }: { m: Metrics }) {
  return (
    <div className="stats">
      <Stat label="Trades" value={m.total_trades} sub={`${m.winning_trades} won, ${m.losing_trades} lost`} />
      <Stat label="Win rate" value={pct(m.win_rate)} />
      <Stat label="Net P&L" value={rupees(m.net_pnl)} tone={signClass(m.net_pnl)} sub={`${pct(m.return_pct)} of capital`} />
      <Stat label="Profit factor" value={num(m.profit_factor)} />
      <Stat label="Expectancy" value={rupees(m.expectancy)} sub="per trade" />
      <Stat label="Average R" value={num(m.average_r_multiple)} />
      <Stat label="Max drawdown" value={rupees(m.max_drawdown)} tone="neg" sub={pct(m.max_drawdown_pct)} />
      <Stat label="Sharpe" value={num(m.sharpe_ratio)} sub={`Sortino ${num(m.sortino_ratio)}`} />
      <Stat label="Average win / loss" value={`${rupees(m.average_win)} / ${rupees(m.average_loss)}`} />
      <Stat label="Streaks" value={`${m.consecutive_wins} wins / ${m.consecutive_losses} losses`} />
      <Stat label="Holding time" value={`${num(m.average_holding_hours, 1)} h`} sub="average" />
      <Stat label="Costs paid" value={rupees(m.total_costs)} />
    </div>
  );
}

const DEFAULT = {
  instrument: "NIFTY", timeframe: "15m", start: "", end: "", signal_source: "aggregate",
  strategies: [] as string[], patterns: "all", candlesticks: "all",
  min_confirmations: 2, window: 3, regime_filter: "penalize",
  stop_method: "combined", atr_multiple: 2, rr: "1, 2, 3", fractions: "0.5, 0.25, 0.25",
  trailing: ["breakeven", "chandelier"] as string[], entry: "next_open",
  risk_per_trade: 1, lot_size: 1, capital: 1000000, max_trades_per_day: 5,
  cost_preset: "zerodha_futures_2026", slippage_bps: 1, intrabar: "",
};

const EXIT_3R = { atr_multiple: 2, rr: "3", fractions: "1", trailing: ["breakeven"] };
const EXIT_15_3R = { atr_multiple: 1.5, rr: "1.5, 3", fractions: "0.5, 0.5", trailing: ["breakeven", "chandelier"] };
const PERIOD = { instrument: "NIFTY", timeframe: "15m", start: "2026-07-01", end: "2026-11-27", max_trades_per_day: 4 };

/** The setups that made money in both Jul-Sep and Oct-Nov 2026 in the options ranking
 *  (reports/strategy_ranking_options_Jul-Nov2026.csv), plus the tuned combined signal. */
export const PRESETS: { label: string; hint: string; values: Partial<typeof DEFAULT> }[] = [
  { label: "1. MACD Momentum, 1.5R+3R", hint: "STR-08", values: { ...PERIOD, ...EXIT_15_3R, signal_source: "STR-08" } },
  { label: "2. Ichimoku, 3R only", hint: "STR-13", values: { ...PERIOD, ...EXIT_3R, signal_source: "STR-13" } },
  { label: "3. Supertrend, 3R only", hint: "STR-02", values: { ...PERIOD, ...EXIT_3R, signal_source: "STR-02" } },
  { label: "4. Ichimoku, 1.5R+3R", hint: "STR-13", values: { ...PERIOD, ...EXIT_15_3R, signal_source: "STR-13" } },
  { label: "Tuned combined signal", hint: "3 confirmations, block counter-trend", values: { ...PERIOD, ...EXIT_15_3R, signal_source: "aggregate", min_confirmations: 3, regime_filter: "block" } },
];

export function Backtesting() {
  const role = useSession((s) => s.role);
  const strategies = useStrategies();
  const patterns = usePatternCatalogue();
  const runs = useBacktests();
  const [f, setF] = useState(DEFAULT);
  const [msg, setMsg] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const qc = useQueryClient();
  const current = selected ?? runs.data?.[0]?.job_id ?? null;
  const set = (k: keyof typeof DEFAULT, v: unknown) => setF({ ...f, [k]: v });
  const list = (s: string) => s.split(",").map((x) => parseFloat(x.trim())).filter((x) => !Number.isNaN(x));

  const baseConfig = () => ({
      instrument: f.instrument, timeframe: f.timeframe, start: f.start || null, end: f.end || null,
      strategies: f.strategies.length ? f.strategies : undefined, signal_source: f.signal_source,
      patterns: f.patterns === "all" ? null : [], candlesticks: f.candlesticks === "all" ? null : [],
      aggregation: { min_confirmations: f.min_confirmations, window: f.window, regime_filter: f.regime_filter },
      risk: {
        entry: { method: f.entry }, stop: { method: f.stop_method, atr_multiple: f.atr_multiple },
        targets: { rr: list(f.rr), exit_fractions: list(f.fractions) }, trailing: { methods: f.trailing },
        sizing: { risk_per_trade: f.risk_per_trade / 100, lot_size: f.lot_size },
        limits: { max_trades_per_day: f.max_trades_per_day },
      },
      costs: { preset: f.cost_preset, slippage_bps: f.slippage_bps }, initial_capital: f.capital,
      intrabar_timeframe: f.intrabar || null,
  });

  const submit = async () => {
    setMsg(null);
    const body = baseConfig();
    try {
      const r = await api<{ job_id: string }>("/backtests", { method: "POST", body });
      setSelected(r.job_id);
      qc.invalidateQueries({ queryKey: ["backtests"] });
      setMsg("Backtest queued. The worker runs it; progress appears below.");
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : "Could not queue the backtest");
    }
  };

  return (
    <>
      <PageHead title="Backtesting">Event-driven replay of stored candles: entries on the next candle, gaps filled at the open, and the stop assumed first when a candle touches both stop and target (unless you supply 5-minute data).</PageHead>
      <Panel title="Configure a backtest">
        <div className="grid" style={{ gap: 14 }}>
          <div className="field">Tested setups (fills the form; then choose Run backtest)
            <div className="seg" role="group" aria-label="Tested setups">{PRESETS.map((p) => (
              <button key={p.label} type="button" title={p.hint} onClick={() => { setF({ ...DEFAULT, ...p.values }); setMsg(`${p.label} loaded. Choose Run backtest.`); }}>{p.label}</button>
            ))}</div>
          </div>
          <div className="toolbar">
            <label className="field">Index<select value={f.instrument} onChange={(e) => set("instrument", e.target.value)}>{INSTRUMENTS.map((i) => <option key={i}>{i}</option>)}</select></label>
            <label className="field">Timeframe<select value={f.timeframe} onChange={(e) => set("timeframe", e.target.value)}>{TIMEFRAMES.map((t) => <option key={t}>{t}</option>)}</select></label>
            <label className="field">From<input type="date" value={f.start} onChange={(e) => set("start", e.target.value)} /></label>
            <label className="field">To<input type="date" value={f.end} onChange={(e) => set("end", e.target.value)} /></label>
            <label className="field">Signal source<select value={f.signal_source} onChange={(e) => set("signal_source", e.target.value)}>
              <option value="aggregate">Combined research signal</option><option value="patterns">Chart patterns only</option><option value="candlesticks">Candlesticks only</option>
              {strategies.data?.map((s) => <option key={s.id} value={s.id}>{s.id} {s.name}</option>)}
            </select></label>
            <label className="field">Chart patterns<select value={f.patterns} onChange={(e) => set("patterns", e.target.value)}><option value="all">All {patterns.data?.chart_patterns.length ?? 20}</option><option value="none">Off</option></select></label>
            <label className="field">Candlesticks<select value={f.candlesticks} onChange={(e) => set("candlesticks", e.target.value)}><option value="all">All 12</option><option value="none">Off</option></select></label>
          </div>
          <fieldset style={{ border: "1px solid var(--rule-soft)", borderRadius: 6, padding: "8px 12px" }}>
            <legend className="muted">Strategies (none selected means all 16)</legend>
            <div className="toolbar">{strategies.data?.map((s) => (
              <label key={s.id} style={{ display: "flex", gap: 4, alignItems: "center", fontSize: 13 }}>
                <input type="checkbox" checked={f.strategies.includes(s.id)} onChange={(e) => set("strategies", e.target.checked ? [...f.strategies, s.id] : f.strategies.filter((x) => x !== s.id))} />{s.id}
              </label>
            ))}</div>
          </fieldset>
          <div className="toolbar">
            <label className="field">Confirmations needed<input type="number" min={1} max={6} value={f.min_confirmations} onChange={(e) => set("min_confirmations", Number(e.target.value))} /></label>
            <label className="field">Signal window (candles)<input type="number" min={1} max={20} value={f.window} onChange={(e) => set("window", Number(e.target.value))} /></label>
            <label className="field">Trend regime<select value={f.regime_filter} onChange={(e) => set("regime_filter", e.target.value)}><option value="penalize">Lower quality when counter-trend</option><option value="block">Block counter-trend</option><option value="off">Ignore</option></select></label>
            <label className="field">Entry<select value={f.entry} onChange={(e) => set("entry", e.target.value)}><option value="next_open">Next candle open</option><option value="confirmation">After a confirming candle</option><option value="breakout">Breakout of signal candle</option><option value="pullback">Pullback limit</option><option value="reference">Limit at signal close</option></select></label>
            <label className="field">Initial stop<select value={f.stop_method} onChange={(e) => set("stop_method", e.target.value)}><option value="combined">Swing or ATR (tighter)</option><option value="atr">ATR</option><option value="swing">Swing</option><option value="strategy">Strategy invalidation</option><option value="supertrend">Supertrend</option></select></label>
            <label className="field">ATR multiple<input type="number" step={0.1} min={0.1} value={f.atr_multiple} onChange={(e) => set("atr_multiple", Number(e.target.value))} /></label>
            <label className="field">Targets (R)<input value={f.rr} onChange={(e) => set("rr", e.target.value)} /></label>
            <label className="field">Exit fractions<input value={f.fractions} onChange={(e) => set("fractions", e.target.value)} /></label>
          </div>
          <div className="toolbar">
            <div className="field">Trailing stop
              <div className="seg" role="group" aria-label="Trailing methods">{["breakeven", "atr", "chandelier", "ema", "supertrend", "swing"].map((t) => (
                <button key={t} type="button" aria-pressed={f.trailing.includes(t)} onClick={() => set("trailing", f.trailing.includes(t) ? f.trailing.filter((x) => x !== t) : [...f.trailing, t])}>{t}</button>
              ))}</div>
            </div>
            <label className="field">Risk per trade (%)<input type="number" step={0.1} min={0.1} max={10} value={f.risk_per_trade} onChange={(e) => set("risk_per_trade", Number(e.target.value))} /></label>
            <label className="field">Max trades per day<input type="number" min={1} max={20} value={f.max_trades_per_day} onChange={(e) => set("max_trades_per_day", Number(e.target.value))} /></label>
            <label className="field">Lot size<input type="number" min={1} value={f.lot_size} onChange={(e) => set("lot_size", Number(e.target.value))} /></label>
            <label className="field">Capital (₹)<input type="number" min={10000} step={10000} value={f.capital} onChange={(e) => set("capital", Number(e.target.value))} /></label>
            <label className="field">Costs<select value={f.cost_preset} onChange={(e) => set("cost_preset", e.target.value)}><option value="zerodha_futures_2026">Zerodha futures charges</option><option value="zero">No charges</option></select></label>
            <label className="field">Slippage (bps)<input type="number" step={0.5} min={0} value={f.slippage_bps} onChange={(e) => set("slippage_bps", Number(e.target.value))} /></label>
            <label className="field">Resolve candles with<select value={f.intrabar} onChange={(e) => set("intrabar", e.target.value)}><option value="">Conservative rule</option><option value="5m">Stored 5m candles</option><option value="15m">Stored 15m candles</option></select></label>
          </div>
          <div className="toolbar"><button className="btn" disabled={role !== "operator"} onClick={submit}>Run backtest</button>{msg && <span className="muted" role="status">{msg}</span>}</div>
        </div>
      </Panel>
      <ValidationForm base={baseConfig} signalSource={f.signal_source} picked={f.strategies} onQueued={(id) => { setSelected(id); qc.invalidateQueries({ queryKey: ["backtests"] }); }} />
      <div className="grid cols-2" style={{ marginTop: 16, gridTemplateColumns: "minmax(0, 2fr) minmax(0, 5fr)" }}>
        <Panel title="Runs" flush>
          <Q q={runs} what="backtests" empty={(d) => d.length === 0}>
            {(list) => (
              <div className="table-wrap" style={{ maxHeight: 640 }}>
                <table className="data">
                  <thead><tr><th>Run</th><th>Status</th><th className="num">Net P&L</th></tr></thead>
                  <tbody>{list.map((b) => (
                    <tr key={b.job_id} className={`clickable ${current === b.job_id ? "selected" : ""}`} onClick={() => setSelected(b.job_id)}>
                      <td>{b.instrument} {b.timeframe}{b.kind === "validation" ? ", validation" : ""}<div className="muted">{b.signal_source}, {fmtDateTime(b.created_at)}</div></td>
                      <td>{b.status === "RUNNING" ? `Running ${Math.round(b.progress * 100)}%` : b.status.toLowerCase()}</td>
                      <td className={`num ${signClass(b.metrics?.net_pnl)}`}>{rupees(b.metrics?.net_pnl)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </Q>
        </Panel>
        {current ? <RunView jobId={current} /> : <Panel title="Results"><p className="muted">Run a backtest to see results.</p></Panel>}
      </div>
    </>
  );
}

function RunView({ jobId }: { jobId: string }) {
  const run = useBacktest(jobId);
  const qc = useQueryClient();
  const running = run.data && ["QUEUED", "RUNNING"].includes(run.data.status);
  useStream(`/ws/v1/backtests/${jobId}`, {
    enabled: !!running,
    onMessage: (m) => {
      if (["COMPLETED", "FAILED"].includes(String(m.payload.status))) qc.invalidateQueries({ predicate: (q) => String(q.queryKey[0]).startsWith("backtest") });
      else qc.setQueryData(["backtest", jobId], (old: object | undefined) => old && { ...old, ...m.payload });
    },
  });
  const done = run.data?.status === "COMPLETED";
  const isBacktest = done && run.data?.kind !== "validation";
  const equity = useBacktestEquity(isBacktest ? jobId : null);
  const trades = useBacktestTrades(isBacktest ? jobId : null);
  const [pick, setPick] = useState<BacktestTrade | null>(null);

  if (!run.data) return <Panel title="Results"><Q q={run} what="backtest">{() => null}</Q></Panel>;
  const r = run.data;
  return (
    <div className="grid" style={{ alignContent: "start" }}>
      <Panel title={`${r.instrument} ${r.timeframe}, ${r.signal_source}`} hint={`Config ${r.config_hash.slice(0, 10)}${r.result_hash ? `, result ${r.result_hash.slice(0, 10)}` : ""}`} flush>
        {r.status === "FAILED" && <p className="state error">{r.error}</p>}
        {running && <div className="state" role="status">{r.status === "QUEUED" ? "Waiting for the worker…" : `Running: ${Math.round(r.progress * 100)}%`}<progress max={1} value={r.progress} style={{ display: "block", margin: "10px auto", width: "60%" }} /></div>}
        {r.metrics && <MetricsGrid m={r.metrics} />}
        {r.warnings.length > 0 && <ul className="reasons" style={{ padding: "10px 32px" }}>{r.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
      </Panel>
      {isBacktest && <OptionsPanel jobId={jobId} />}
      {done && r.kind === "validation" && "validation" in r.breakdown && <ValidationView report={r.breakdown.validation as unknown as ValidationReport} />}
      {done && r.kind !== "validation" && (
        <Panel title="Equity and drawdown">
          <Q q={equity} what="equity curve">{(d) => (<><EquityCurve points={d.equity} /><DrawdownCurve points={d.drawdown} /></>)}</Q>
        </Panel>
      )}
      {done && r.kind !== "validation" && (
        <Panel title="Trades" hint="Select a trade to replay it" flush>
          <Q q={trades} what="trades" empty={(d) => d.length === 0}>
            {(list) => (
              <div className="table-wrap" style={{ maxHeight: 360 }}>
                <table className="data">
                  <thead><tr><th>Trade</th><th>Side</th><th>Entry (IST)</th><th>Exit (IST)</th><th className="num">Entry</th><th className="num">Exit</th><th className="num">Initial SL</th><th>Exit reason</th><th className="num">R</th><th className="num">Net P&L</th></tr></thead>
                  <tbody>{list.map((t) => (
                    <tr key={t.trade_ref} className={`clickable ${pick?.trade_ref === t.trade_ref ? "selected" : ""}`} onClick={() => setPick(t)}>
                      <td>{t.trade_ref}</td><td><Dir d={t.direction} /></td><td>{fmtDateTime(t.entry_time)}</td><td>{fmtDateTime(t.exit_time)}</td>
                      <td className="num">{num(t.entry_price)}</td><td className="num">{num(t.exit_price)}</td><td className="num">{num(t.initial_sl)}</td>
                      <td>{t.exit_reason.replaceAll("_", " ")}</td><td className="num">{num(t.r_multiple)}</td><td className={`num ${signClass(t.net_pnl)}`}>{rupees(t.net_pnl)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </Q>
        </Panel>
      )}
      {pick && <TradeReplay jobId={jobId} trade={pick} instrument={r.instrument} timeframe={r.timeframe} />}
    </div>
  );
}

/** The run's trades as 1-strike-ITM calls/puts with 2/5/10 lots and Zerodha charges. */
export function OptionsPanel({ jobId }: { jobId: string }) {
  const opts = useBacktestOptions(jobId);
  return (
    <Panel title="As options (1 strike ITM, 2/5/10 lots)" hint="Premiums modelled from India VIX, not real option prices" flush>
      <Q q={opts} what="options view">
        {(v) => {
          const s = v.summary;
          if (!s.total_trades) return <p className="state">No trades in this run.</p>;
          return (
            <>
              <div className="stats">
                <Stat label="Option trades" value={s.total_trades} sub={`${num(s.trades_per_day)} per day`} />
                <Stat label="Win rate" value={pct(s.win_rate)} />
                <Stat label="Net P&L" value={rupees(s.net_pnl)} tone={signClass(s.net_pnl)} sub={`${pct(s.return_pct)} of capital, after charges`} />
                <Stat label="Profit factor" value={num(s.profit_factor)} />
                <Stat label="Max drawdown" value={pct(s.max_drawdown_pct)} tone="neg" />
                <Stat label="Charges paid" value={rupees(s.total_charges)} sub={`${rupees(s.avg_charges_per_trade)} per trade`} />
                <Stat label="Planned risk:reward" value={s.avg_planned_rr_after_charges ? `1 : ${num(s.avg_planned_rr_after_charges)}` : "–"} sub="after charges" />
              </div>
              <div className="table-wrap" style={{ maxHeight: 360 }}>
                <table className="data">
                  <thead><tr><th>Entry (IST)</th><th>Contract</th><th className="num">Confidence</th><th className="num">Lots</th><th className="num">Buy</th><th className="num">Sell (avg)</th><th className="num">Charges</th><th className="num">Net P&L</th><th className="num">R:R planned</th></tr></thead>
                  <tbody>{v.trades.map((t) => (
                    <tr key={t.trade_ref}>
                      <td>{fmtDateTime(t.entry_time)}</td><td>{t.contract}</td><td className="num">{num(t.confidence, 1)}</td><td className="num">{t.lots}</td>
                      <td className="num">{num(t.premium_entry)}</td><td className="num">{num(t.premium_exit)}</td><td className="num">{rupees(t.charges.total)}</td>
                      <td className={`num ${signClass(t.net_pnl)}`}>{rupees(t.net_pnl)}</td><td className="num">{t.planned_rr_after_charges ? `1 : ${num(t.planned_rr_after_charges)}` : "–"}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            </>
          );
        }}
      </Q>
    </Panel>
  );
}

function TradeReplay({ jobId, trade, instrument, timeframe }: { jobId: string; trade: BacktestTrade; instrument: "NIFTY" | "BANKNIFTY"; timeframe: "5m" | "15m" | "1h" | "1d" }) {
  const candles = useCandles(instrument, timeframe, 20000);
  const events = useBacktestEvents(jobId, trade.trade_ref);
  const view = useMemo(() => {
    const list = candles.data?.candles ?? [];
    const a = list.findIndex((c) => c.time >= trade.entry_time);
    const b = list.findIndex((c) => c.time > trade.exit_time);
    return list.slice(Math.max(0, a - 40), b < 0 ? undefined : b + 15);
  }, [candles.data, trade]);
  const long = trade.direction === "LONG";
  const markers: Marker[] = [
    { time: trade.entry_time, position: long ? "belowBar" : "aboveBar", color: long ? "#0e7c6b" : "#b23a48", shape: long ? "arrowUp" : "arrowDown", text: "Entry" },
    ...trade.legs.map((l) => ({ time: l.time, position: (long ? "aboveBar" : "belowBar") as Marker["position"], color: "#3b3f8f", shape: "square" as const, text: "Exit" })),
  ];
  const stopSteps = (events.data ?? []).filter((e) => e.type === "SL_UPDATED");
  const slLine = [{ time: trade.entry_time, price: trade.initial_sl }, ...stopSteps.map((e) => ({ time: e.time, price: Number(e.payload.new) })), { time: trade.exit_time, price: stopSteps.length ? Number(stopSteps[stopSteps.length - 1].payload.new) : trade.initial_sl }];
  const lines = [{ name: "stop", points: slLine, color: "#b23a48" }, ...trade.targets.map((t, i) => ({ name: `target ${i + 1}`, points: [{ time: trade.entry_time, price: t }, { time: trade.exit_time, price: t }], color: "#0e7c6b" }))];
  return (
    <Panel title={`Replay of ${trade.trade_ref}`} hint="Red: stop-loss as it trailed. Green: targets.">
      {view.length > 0 && <CandleChart candles={view} markers={markers} lines={lines} height={320} daily={timeframe === "1d"} />}
      <Q q={events} what="trade events">
        {(list) => <ul className="timeline" style={{ marginTop: 10 }}>{list.map((e) => <li key={e.sequence}><span>{fmtDateTime(e.time)}</span><span>{({ SIMULATED_ENTRY: "Entered", SL_UPDATED: "Stop moved", TARGET_REACHED: "Target reached", SIMULATED_EXIT: "Exited" } as Record<string, string>)[e.type] ?? e.type}</span><span className="muted">{Object.entries(e.payload).filter(([k]) => ["price", "new", "previous", "reason", "method", "target", "net_pnl", "quantity"].includes(k)).map(([k, v]) => `${k.replace("_", " ")} ${typeof v === "number" ? num(v) : String(v).replaceAll("_", " ")}`).join(", ")}</span></li>)}</ul>}
      </Q>
    </Panel>
  );
}

const OBJECTIVES: Record<string, string> = { expectancy_r: "Average R per trade", net_pnl: "Net P&L", profit_factor: "Profit factor", sharpe: "Sharpe ratio" };

/** Parse "fast: 5, 9, 13" lines into a grid for one strategy. Values stay numbers where they parse. */
export function parseGrid(text: string): Record<string, (number | string | boolean)[]> {
  const out: Record<string, (number | string | boolean)[]> = {};
  for (const line of text.split("\n")) {
    const [k, v] = line.split(":");
    if (!k?.trim() || v === undefined) continue;
    out[k.trim()] = v.split(",").map((x) => x.trim()).filter(Boolean).map((x) => (x === "true" ? true : x === "false" ? false : Number.isNaN(Number(x)) ? x : Number(x)));
  }
  return out;
}

function ValidationForm({ base, signalSource, picked, onQueued }: { base: () => Record<string, unknown>; signalSource: string; picked: string[]; onQueued: (id: string) => void }) {
  const role = useSession((s) => s.role);
  const strategies = useStrategies();
  const [method, setMethod] = useState<"splits" | "rolling">("splits");
  const defaultSid = signalSource.startsWith("STR-") ? signalSource : picked[0] ?? "STR-01";
  const [sid, setSid] = useState(defaultSid);
  const [grid, setGrid] = useState("fast: 5, 9, 13\nslow: 21, 34");
  const [objective, setObjective] = useState("expectancy_r");
  const [minTrades, setMinTrades] = useState(20);
  const [months, setMonths] = useState({ train: 12, test: 3 });
  const [splits, setSplits] = useState({ training: ["2021-01-01", "2023-12-31"], validation: ["2024-01-01", "2024-12-31"], test: ["2025-01-01", "2026-12-31"] });
  const [msg, setMsg] = useState<string | null>(null);
  const strategy = strategies.data?.find((s) => s.id === sid);

  const run = async () => {
    setMsg(null);
    const validation = {
      method, grid: { [sid]: parseGrid(grid) }, objective, min_trades: minTrades,
      train_months: months.train, test_months: months.test,
      splits: Object.fromEntries(Object.entries(splits).map(([k, [start, end]]) => [k, { start, end }])),
    };
    try {
      const r = await api<{ job_id: string }>("/backtests/validation", { method: "POST", body: { base: { ...base(), per_source_breakdown: false }, validation } });
      onQueued(r.job_id);
      setMsg("Validation queued. It runs one backtest per parameter combination and period, so it takes longer than a single backtest.");
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : "Could not queue the validation");
    }
  };

  return (
    <Panel title="Validate parameters" hint="Uses the configuration above as the base">
      <div className="grid" style={{ gap: 14 }}>
        <p className="muted">Parameters are chosen on the training and validation periods only. The test period is removed before the choice is made and evaluated once with the chosen parameters frozen.</p>
        <div className="toolbar">
          <div className="field">Method
            <div className="seg" role="group" aria-label="Validation method">
              <button type="button" aria-pressed={method === "splits"} onClick={() => setMethod("splits")}>Train / validate / test</button>
              <button type="button" aria-pressed={method === "rolling"} onClick={() => setMethod("rolling")}>Rolling walk-forward</button>
            </div>
          </div>
          <label className="field">Strategy to tune<select value={sid} onChange={(e) => setSid(e.target.value)}>{strategies.data?.map((s) => <option key={s.id} value={s.id}>{s.id} {s.name}</option>)}</select></label>
          <label className="field">Choose by<select value={objective} onChange={(e) => setObjective(e.target.value)}>{Object.entries(OBJECTIVES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="field">Minimum trades per period<input type="number" min={1} value={minTrades} onChange={(e) => setMinTrades(Number(e.target.value))} /></label>
        </div>
        <div className="toolbar" style={{ alignItems: "flex-start" }}>
          <label className="field" style={{ minWidth: 240 }}>Values to try, one parameter per line
            <textarea rows={4} value={grid} onChange={(e) => setGrid(e.target.value)} aria-label="Parameter grid" style={{ fontFamily: "inherit" }} />
          </label>
          {strategy && <p className="muted" style={{ fontSize: 12, maxWidth: 360 }}>Parameters of {strategy.id}: {Object.entries(strategy.params).map(([k, v]) => `${k} (default ${v})`).join(", ")}. At most 200 combinations.</p>}
          {method === "splits" ? (
            <div className="grid" style={{ gap: 6 }}>
              {(["training", "validation", "test"] as const).map((k) => (
                <div key={k} className="toolbar" style={{ gap: 8 }}>
                  <span style={{ width: 80, textTransform: "capitalize" }}>{k}</span>
                  <input type="date" aria-label={`${k} start`} value={splits[k][0]} onChange={(e) => setSplits({ ...splits, [k]: [e.target.value, splits[k][1]] })} />
                  <input type="date" aria-label={`${k} end`} value={splits[k][1]} onChange={(e) => setSplits({ ...splits, [k]: [splits[k][0], e.target.value] })} />
                </div>
              ))}
            </div>
          ) : (
            <>
              <label className="field">Training window (months)<input type="number" min={1} max={60} value={months.train} onChange={(e) => setMonths({ ...months, train: Number(e.target.value) })} /></label>
              <label className="field">Out-of-sample block (months)<input type="number" min={1} max={24} value={months.test} onChange={(e) => setMonths({ ...months, test: Number(e.target.value) })} /></label>
            </>
          )}
        </div>
        <div className="toolbar"><button className="btn" disabled={role !== "operator"} onClick={run}>Run validation</button>{msg && <span className="muted" role="status">{msg}</span>}</div>
      </div>
    </Panel>
  );
}

const fmtParams = (p: Record<string, Record<string, unknown>> | null | undefined) =>
  p ? Object.entries(p).map(([sid, v]) => `${sid} ${Object.entries(v).map(([k, x]) => `${k}=${String(x)}`).join(", ")}`).join("; ") : "none";

function ValidationView({ report }: { report: ValidationReport }) {
  if (report.method === "rolling") {
    return (
      <Panel title="Rolling walk-forward" hint={`Chosen by ${OBJECTIVES[report.objective] ?? report.objective}`} flush>
        <div className="stats">
          <Stat label="Folds" value={report.folds?.length ?? 0} sub={report.status} />
          <Stat label="Folds positive out of sample" value={report.folds_positive ?? 0} />
          <Stat label="Mean out-of-sample score" value={num(report.out_of_sample_mean)} />
        </div>
        <div className="table-wrap"><table className="data">
          <thead><tr><th>Choose on</th><th>Test on</th><th>Chosen parameters</th><th className="num">In-sample</th><th className="num">Out-of-sample</th><th className="num">Trades</th><th className="num">Net P&L</th></tr></thead>
          <tbody>{report.folds?.map((f, i) => (
            <tr key={i}><td>{f.train.start} to {f.train.end}</td><td>{f.test.start} to {f.test.end}</td><td>{fmtParams(f.selected)}</td>
              <td className="num">{num(f.in_sample_score)}</td><td className={`num ${signClass(f.out_of_sample_score)}`}>{num(f.out_of_sample_score)}</td>
              <td className="num">{f.out_of_sample?.total_trades ?? "—"}</td><td className={`num ${signClass(f.out_of_sample?.net_pnl)}`}>{rupees(f.out_of_sample?.net_pnl)}</td></tr>
          ))}</tbody>
        </table></div>
      </Panel>
    );
  }
  const sel = report.selection;
  return (
    <>
      <Panel title="Train / validate / test" hint={report.status}>
        <div className="grid" style={{ gap: 12 }}>
          <table className="data">
            <thead><tr><th>Period</th><th>Data</th><th className="num">Coverage</th></tr></thead>
            <tbody>{(["training", "validation", "test"] as const).map((k) => {
              const c = report.coverage?.[k];
              return <tr key={k}><td style={{ textTransform: "capitalize" }}>{k}</td><td>{c?.available ? "available" : `not evaluated: ${String(c?.reason ?? "incomplete")}`}</td><td className="num">{pct(c?.coverage ?? null)}</td></tr>;
            })}</tbody>
          </table>
          {sel && <p><strong>{sel.selected ? `Chosen: ${fmtParams(sel.selected)}` : "No parameter set had enough trades in both periods."}</strong> <span className="muted">Verdict: {sel.verdict}</span></p>}
        </div>
      </Panel>
      {report.test && <Panel title="Test period, parameters frozen" hint={`Parameters ${report.test.params_hash.slice(0, 10)}`} flush><MetricsGrid m={report.test.metrics} /></Panel>}
      {sel && sel.candidates.length > 0 && (
        <Panel title="Every combination tried" flush>
          <div className="table-wrap" style={{ maxHeight: 320 }}><table className="data">
            <thead><tr><th>Parameters</th><th className="num">Training</th><th className="num">Validation</th><th>Enough trades</th></tr></thead>
            <tbody>{sel.candidates.map((c, i) => <tr key={i}><td>{fmtParams(c.params)}</td><td className="num">{num(c.train_score)}</td><td className={`num ${signClass(c.validation_score)}`}>{num(c.validation_score)}</td><td>{c.eligible ? "yes" : "no"}</td></tr>)}</tbody>
          </table></div>
        </Panel>
      )}
    </>
  );
}
