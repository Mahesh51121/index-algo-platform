import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Dir, PageHead, Panel, Stat } from "../components/Panel";
import { Q } from "../components/States";
import { useTradeLog } from "../hooks/queries";
import { useStream } from "../hooks/useStream";
import { INSTRUMENTS, type TradeLogRow } from "../types/api";
import { download, toCsv } from "../utils/download";
import { fmtDateTime, num, pct, rupees, signClass } from "../utils/format";

const REASON: Record<string, string> = {
  stop: "Stop-loss (initial or trailed)", stop_gap: "Stop, gapped through", stop_ambiguous_bar: "Stop (stop and target in one candle)",
  stop_intrabar_resolved: "Stop (confirmed on 5m data)", stop_on_entry_bar: "Stop on entry candle",
  target_1: "Target 1", target_2: "Target 2", target_3: "Target 3", target_gap: "Target, gapped through",
  session_close: "Session close", missed_session_close: "Session close (late candle)", opposite_signal: "Opposite signal",
  strategy_exit: "Strategy exit", session_stopped: "Session stopped", end_of_data: "End of data",
};
const reason = (r: string) => REASON[r] ?? r.replaceAll("_", " ");

export function TradeLog() {
  const [kind, setKind] = useState<string>("");
  const [status, setStatus] = useState<string>("");
  const [instrument, setInstrument] = useState<string>("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const qc = useQueryClient();
  const query = {
    kind: kind || undefined, status: status || undefined, instrument: instrument || undefined,
    start: start ? `${start}T00:00:00+05:30` : undefined, end: end ? `${end}T23:59:59+05:30` : undefined,
  };
  const log = useTradeLog(query);
  useStream("/ws/v1/paper", { onMessage: () => qc.invalidateQueries({ queryKey: ["trade-log"] }) });

  const exportCsv = (rows: TradeLogRow[]) => download(`trade-log-${new Date().toISOString().slice(0, 10)}.csv`, toCsv(
    ["trade", "session", "kind", "index", "timeframe", "source", "direction", "status", "quantity", "entry_time", "entry_price", "initial_sl", "current_sl", "targets", "exit_time", "exit_price", "exit_reasons", "realized_pnl", "unrealized_pnl", "simulated"],
    rows.map((t) => [t.trade_ref, t.session_name || t.session_id, t.session_kind, t.instrument, t.timeframe, t.source, t.direction, t.status, t.quantity, t.entry_time, t.entry_price, t.initial_sl, t.current_sl, t.targets, t.exit_time, t.exit_price, t.exit_reasons, t.realized_pnl, t.unrealized_pnl, "yes"]),
  ), "text/csv");

  return (
    <>
      <PageHead title="Trade log" actions={log.data && <button className="btn quiet" disabled={!log.data.trades.length} onClick={() => exportCsv(log.data!.trades)}>Export CSV</button>}>
        Every trade from every paper session, live and replay, newest first. These are simulated trades: no order was sent to a broker.
      </PageHead>
      <Panel title="Filter">
        <div className="toolbar">
          <label className="field">Session type<select value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All</option><option value="live">Live paper</option><option value="replay">Replay</option></select></label>
          <label className="field">Status<select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option><option value="OPEN">Open</option><option value="CLOSED">Closed</option></select></label>
          <label className="field">Index<select value={instrument} onChange={(e) => setInstrument(e.target.value)}><option value="">Both</option>{INSTRUMENTS.map((i) => <option key={i}>{i}</option>)}</select></label>
          <label className="field">Entered from<input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label className="field">to<input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        </div>
      </Panel>
      <Q q={log} what="trades" empty={(d) => d.trades.length === 0}>
        {(d) => (
          <>
            <Panel title="Totals for these trades" flush>
              <div className="stats">
                <Stat label="Trades" value={d.summary.trades} sub={`${d.summary.open} open, ${d.summary.closed} closed`} />
                <Stat label="Win rate" value={pct(d.summary.win_rate)} sub={`${d.summary.wins} won, ${d.summary.losses} lost`} />
                <Stat label="Realised P&L" value={<span className={signClass(d.summary.realized_pnl)}>{rupees(d.summary.realized_pnl)}</span>} sub="after modelled costs" />
                <Stat label="Unrealised P&L" value={<span className={signClass(d.summary.unrealized_pnl)}>{rupees(d.summary.unrealized_pnl)}</span>} sub="open positions" />
              </div>
            </Panel>
            <Panel title="Trades" hint={d.trades.length >= 2000 ? "Showing the newest 2,000; narrow the dates to see older trades" : undefined} flush>
              <div className="table-wrap" style={{ maxHeight: 640 }}>
                <table className="data">
                  <thead><tr><th>Trade</th><th>Session</th><th>Index</th><th>Source</th><th>Side</th><th className="num">Qty</th><th>Entered</th><th className="num">Entry</th><th className="num">Initial SL</th><th className="num">SL now</th><th>Exited</th><th className="num">Exit</th><th>Why it closed</th><th className="num">P&L</th></tr></thead>
                  <tbody>{d.trades.map((t) => (
                    <tr key={t.id}>
                      <td>{t.trade_ref ?? t.id}<div className="muted">{t.status === "OPEN" ? "Open" : "Closed"}</div></td>
                      <td>{t.session_name || `#${t.session_id}`}<div className="muted">{t.session_kind === "live" ? "Live paper" : "Replay"}</div></td>
                      <td>{t.instrument} {t.timeframe}</td>
                      <td style={{ whiteSpace: "nowrap" }}>{t.source}</td>
                      <td><Dir d={t.direction} /></td>
                      <td className="num">{t.quantity}</td>
                      <td>{t.entry_time ? fmtDateTime(t.entry_time) : "—"}</td>
                      <td className="num">{num(t.entry_price)}</td>
                      <td className="num">{num(t.initial_sl)}</td>
                      <td className="num">{num(t.current_sl)}</td>
                      <td>{t.exit_time ? fmtDateTime(t.exit_time) : "—"}</td>
                      <td className="num">{num(t.exit_price)}</td>
                      <td>{t.exit_reasons.map(reason).join(", ") || "—"}</td>
                      <td className={`num ${signClass(t.status === "OPEN" ? t.unrealized_pnl : t.realized_pnl)}`}>{rupees(t.status === "OPEN" ? t.unrealized_pnl : t.realized_pnl)}{t.status === "OPEN" && <div className="muted">unrealised</div>}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            </Panel>
          </>
        )}
      </Q>
    </>
  );
}
