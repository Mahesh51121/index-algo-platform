import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { SignedBars } from "../charts/Curves";
import { Panel, PageHead } from "../components/Panel";
import { Q } from "../components/States";
import { useBacktest, useBacktests, usePaperSessions, usePatternStats } from "../hooks/queries";
import { api } from "../services/api";
import type { Metrics } from "../types/api";
import { num, pct, rupees, signClass } from "../utils/format";
import { MetricsGrid } from "./Backtesting";

const ROWS: [string, string, (m: Metrics) => string][] = [
  ["total_trades", "Trades", (m) => String(m.total_trades ?? "—")],
  ["win_rate", "Win rate", (m) => pct(m.win_rate)],
  ["profit_factor", "Profit factor", (m) => num(m.profit_factor)],
  ["expectancy", "Expectancy", (m) => rupees(m.expectancy)],
  ["net_pnl", "Net P&L", (m) => rupees(m.net_pnl)],
  ["max_drawdown_pct", "Max drawdown", (m) => pct(m.max_drawdown_pct)],
  ["sharpe_ratio", "Sharpe", (m) => num(m.sharpe_ratio)],
  ["sortino_ratio", "Sortino", (m) => num(m.sortino_ratio)],
  ["average_r_multiple", "Average R", (m) => num(m.average_r_multiple)],
];

function download(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  a.click();
  URL.revokeObjectURL(url);
}

export function Reports() {
  const runs = useBacktests();
  const completed = runs.data?.filter((b) => b.status === "COMPLETED" && b.kind !== "validation") ?? [];
  const [jobId, setJobId] = useState<string>("");
  const current = jobId || completed[0]?.job_id || null;
  const run = useBacktest(current);
  const patternStats = usePatternStats(run.data?.instrument);
  const sessions = usePaperSessions();
  const [paperId, setPaperId] = useState<number | null>(null);
  const cmp = useQuery({
    queryKey: ["test-vs-paper", paperId],
    queryFn: () => api<{ paper: Metrics; backtest: { job_id: string; metrics: Metrics } | null; note: string }>("/reports/test-vs-paper", { query: { session_id: paperId ?? undefined } }),
    enabled: paperId != null,
  });
  const breakdown = useMemo(() => Object.entries(run.data?.breakdown ?? {}), [run.data]);
  const strategiesOnly = breakdown.filter(([k]) => k.startsWith("STR-"));

  const exportCsv = () => {
    if (!run.data?.metrics) return;
    const m = run.data.metrics;
    const lines = ["scope,metric,value", ...ROWS.map(([k, label]) => `overall,${label},${m[k] ?? ""}`)];
    breakdown.forEach(([scope, bm]) => ROWS.forEach(([k, label]) => lines.push(`${scope},${label},${bm[k] ?? ""}`)));
    (m.monthly ?? []).forEach((r) => lines.push(`monthly ${r.period},Net P&L,${r.net_pnl}`));
    download(`backtest-${current}.csv`, lines.join("\n"), "text/csv");
  };

  return (
    <>
      <PageHead title="Reports" actions={
        <div className="toolbar">
          <label className="field">Backtest<select value={current ?? ""} onChange={(e) => setJobId(e.target.value)}>{completed.map((b) => <option key={b.job_id} value={b.job_id}>{b.instrument} {b.timeframe}, {b.signal_source}</option>)}</select></label>
          <button className="btn quiet" disabled={!run.data} onClick={exportCsv}>Export CSV</button>
          <button className="btn quiet" disabled={!run.data} onClick={() => download(`backtest-${current}.json`, JSON.stringify(run.data, null, 2), "application/json")}>Export JSON</button>
        </div>
      }>Performance of a completed backtest, how each evidence source did on its own, and paper results next to the backtest they came from.</PageHead>
      {!completed.length ? <Panel title="No completed backtests"><p className="muted">Run a backtest first.</p></Panel> : (
        <div className="grid">
          <Panel title="Summary" flush><Q q={run} what="report">{(r) => r.metrics ? <MetricsGrid m={r.metrics} /> : null}</Q></Panel>
          <div className="grid cols-2">
            <Panel title="Monthly returns"><SignedBars data={(run.data?.metrics?.monthly ?? []).map((r) => ({ period: r.period, net: r.net_pnl }))} x="period" y="net" /></Panel>
            <Panel title="Yearly returns"><SignedBars data={(run.data?.metrics?.yearly ?? []).map((r) => ({ period: r.period, net: r.net_pnl }))} x="period" y="net" /></Panel>
          </div>
          <Panel title="Strategy comparison" hint="Each source run alone through the same risk and cost model" flush>
            <div className="table-wrap">
              <table className="data">
                <thead><tr><th>Source</th>{ROWS.map(([, l]) => <th key={l} className="num">{l}</th>)}</tr></thead>
                <tbody>{strategiesOnly.map(([k, m]) => <tr key={k}><td>{k}</td>{ROWS.map(([key, l, f]) => <td key={l} className={`num ${key === "net_pnl" ? signClass(m.net_pnl) : ""}`}>{f(m)}</td>)}</tr>)}</tbody>
              </table>
            </div>
          </Panel>
          <div className="grid cols-2">
            <Panel title="Pattern performance" hint="Chart-pattern breakouts traded alone, plus detection statistics" flush>
              {run.data?.breakdown.patterns && <table className="data"><tbody>{ROWS.map(([key, l, f]) => <tr key={l}><td>{l}</td><td className={`num ${key === "net_pnl" ? signClass(run.data!.breakdown.patterns.net_pnl) : ""}`}>{f(run.data!.breakdown.patterns)}</td></tr>)}</tbody></table>}
              <Q q={patternStats} what="pattern statistics" empty={(d) => d.length === 0}>
                {(d) => <table className="data"><thead><tr><th>Pattern</th><th className="num">Detected</th><th className="num">Breakout rate</th><th className="num">Avg quality</th></tr></thead><tbody>{d.map((s) => <tr key={s.pattern_id}><td>{s.pattern_name}</td><td className="num">{s.detected}</td><td className="num">{pct(s.breakout_rate)}</td><td className="num">{num(s.average_quality, 0)}</td></tr>)}</tbody></table>}
              </Q>
            </Panel>
            <Panel title="Candlestick performance" hint="Candlestick signals traded alone" flush>
              {run.data?.breakdown.candlesticks ? <table className="data"><tbody>{ROWS.map(([key, l, f]) => <tr key={l}><td>{l}</td><td className={`num ${key === "net_pnl" ? signClass(run.data!.breakdown.candlesticks.net_pnl) : ""}`}>{f(run.data!.breakdown.candlesticks)}</td></tr>)}</tbody></table> : <p className="state">Candlesticks were off in this backtest.</p>}
            </Panel>
          </div>
          <Panel title="TEST versus paper" actions={<select aria-label="Paper session" value={paperId ?? ""} onChange={(e) => setPaperId(e.target.value ? Number(e.target.value) : null)}><option value="">Choose a paper session…</option>{sessions.data?.map((s) => <option key={s.id} value={s.id}>#{s.id} {s.name} ({s.kind})</option>)}</select>} flush>
            {paperId == null ? <p className="state">Choose a paper session to compare it with its backtest.</p> : (
              <Q q={cmp} what="comparison">
                {(c) => (
                  <>
                    <table className="data">
                      <thead><tr><th>Metric</th><th className="num">Backtest</th><th className="num">Paper</th></tr></thead>
                      <tbody>{ROWS.map(([, l, f]) => <tr key={l}><td>{l}</td><td className="num">{c.backtest ? f(c.backtest.metrics) : "—"}</td><td className="num">{f(c.paper)}</td></tr>)}</tbody>
                    </table>
                    <p className="muted" style={{ padding: "10px 16px" }}>{c.note}</p>
                  </>
                )}
              </Q>
            )}
          </Panel>
        </div>
      )}
    </>
  );
}
