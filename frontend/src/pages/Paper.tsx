import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { EquityCurve } from "../charts/Curves";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { Dir, Panel, PageHead, Stat } from "../components/Panel";
import { Q } from "../components/States";
import { useBacktests, useMode, usePaperEvents, usePaperPortfolio, usePaperSession, usePaperSessions, usePaperTrades } from "../hooks/queries";
import { useStream } from "../hooks/useStream";
import { api, ApiError } from "../services/api";
import { useSession } from "../store/session";
import { fmtDateTime, num, rupees, signClass } from "../utils/format";

const ACTIVE = ["QUEUED", "RUNNING", "PAUSED"];
const statusLabel = (s: string) => s.charAt(0) + s.slice(1).toLowerCase();

export function Paper() {
  const sessions = usePaperSessions();
  const [id, setId] = useState<number | null>(null);
  const qc = useQueryClient();
  useEffect(() => { if (id == null && sessions.data?.length) setId(sessions.data[0].id); }, [sessions.data, id]);
  const stream = useStream("/ws/v1/paper", {
    onMessage: (m) => {
      const sid = (m.payload as { session_id?: number }).session_id;
      ["paper-trades", "paper-portfolio", "paper-events", "paper-session"].forEach((k) => qc.invalidateQueries({ queryKey: [k, sid] }));
      qc.invalidateQueries({ queryKey: ["paper-sessions"] });
    },
  });

  return (
    <>
      <PageHead title="Paper trading" actions={<span className={`chip ${stream === "open" ? "ok" : "warn"}`}>{stream === "open" ? "Live updates on" : stream === "unauthorised" ? "Updates refused: sign in again" : "Reconnecting to updates…"}</span>}>
        Simulated trades only. Replays re-run stored history in TEST mode; live sessions trade the Kite feed in LIVE mode. Both use the backtest's rules.
      </PageHead>
      <div className="grid cols-2" style={{ gridTemplateColumns: "minmax(0, 2fr) minmax(0, 3fr)" }}>
        <div className="grid" style={{ alignContent: "start" }}>
          <NewSession onCreated={setId} />
          <Panel title="Sessions" flush>
            <Q q={sessions} what="paper sessions" empty={(d) => d.length === 0}>
              {(list) => (
                <div className="table-wrap" style={{ maxHeight: 360 }}>
                  <table className="data">
                    <thead><tr><th>Session</th><th>Kind</th><th>Status</th><th className="num">Equity</th></tr></thead>
                    <tbody>{list.map((s) => (
                      <tr key={s.id} className={`clickable ${id === s.id ? "selected" : ""}`} onClick={() => setId(s.id)}>
                        <td>#{s.id} {s.name}<div className="muted">{s.instrument} {s.timeframe}</div></td><td>{s.kind === "live" ? "Live" : "Replay"}</td><td>{statusLabel(s.status)}</td>
                        <td className={`num ${signClass(s.portfolio.equity - s.portfolio.starting_capital)}`}>{rupees(s.portfolio.equity)}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
            </Q>
          </Panel>
        </div>
        {id != null ? <SessionView id={id} /> : <Panel title="Session"><p className="muted">Start a replay or a live session to begin.</p></Panel>}
      </div>
    </>
  );
}

function NewSession({ onCreated }: { onCreated: (id: number) => void }) {
  const role = useSession((s) => s.role);
  const mode = useMode();
  const backtests = useBacktests();
  const qc = useQueryClient();
  const completed = backtests.data?.filter((b) => b.status === "COMPLETED" && b.kind !== "validation") ?? [];
  const live = mode.data?.mode === "LIVE";
  const [form, setForm] = useState({ name: "", from_backtest: "", start: "", end: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const submit = async () => {
    setMsg(null);
    try {
      const body = live
        ? { kind: "live", name: form.name || "Live session", from_backtest: form.from_backtest }
        : { kind: "replay", name: form.name || "Replay", from_backtest: form.from_backtest, replay_start: `${form.start}T00:00:00+05:30`, replay_end: `${form.end}T23:59:00+05:30` };
      const r = await api<{ id: number }>("/paper/sessions", { method: "POST", body });
      qc.invalidateQueries({ queryKey: ["paper-sessions"] });
      onCreated(r.id);
      setMsg(live ? "Live session started." : "Replay queued; the worker runs it now.");
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : "Could not start the session");
    }
  };
  return (
    <Panel title={live ? "Start a live paper session" : "Start a replay"} hint="Uses a tested backtest configuration">
      <div className="toolbar">
        <label className="field">Name<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label className="field">Configuration from backtest
          <select value={form.from_backtest} onChange={(e) => setForm({ ...form, from_backtest: e.target.value })}>
            <option value="">Choose…</option>
            {completed.map((b) => <option key={b.job_id} value={b.job_id}>{b.instrument} {b.timeframe}, {b.signal_source}, {fmtDateTime(b.finished_at)}</option>)}
          </select>
        </label>
        {!live && (<>
          <label className="field">From<input type="date" value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} /></label>
          <label className="field">To<input type="date" value={form.end} onChange={(e) => setForm({ ...form, end: e.target.value })} /></label>
        </>)}
        <button className="btn" disabled={role !== "operator" || !form.from_backtest || (!live && (!form.start || !form.end))} onClick={submit}>{live ? "Start live session" : "Start replay"}</button>
      </div>
      {msg && <p className="muted" role="status" style={{ marginTop: 8 }}>{msg}</p>}
    </Panel>
  );
}

function SessionView({ id }: { id: number }) {
  const role = useSession((s) => s.role);
  const session = usePaperSession(id);
  const trades = usePaperTrades(id);
  const pf = usePaperPortfolio(id);
  const events = usePaperEvents(id);
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState<null | "stop" | "reset">(null);
  const [err, setErr] = useState<string | null>(null);
  const refresh = () => qc.invalidateQueries({ predicate: (q) => String(q.queryKey[0]).startsWith("paper") });
  const act = async (path: string, body?: unknown) => {
    setErr(null);
    try { await api(path, { method: "POST", body }); setConfirm(null); refresh(); }
    catch (e) { setErr(e instanceof ApiError ? e.message : "Request failed"); }
  };
  const s = session.data;
  const open = trades.data?.filter((t) => t.status === "OPEN") ?? [];
  const closed = trades.data?.filter((t) => t.status !== "OPEN") ?? [];
  const operator = role === "operator";

  return (
    <div className="grid" style={{ alignContent: "start" }}>
      <Panel title={s ? `#${s.id} ${s.name}` : "Session"} hint={s ? `${s.instrument} ${s.timeframe}, ${statusLabel(s.status)}${s.last_bar_time ? `, last candle ${fmtDateTime(s.last_bar_time)}` : ""}` : undefined}
        actions={s && ACTIVE.includes(s.status) && operator ? (
          <div className="toolbar">
            {s.status === "PAUSED"
              ? <button className="btn quiet" onClick={() => act(`/paper/sessions/${id}/resume`)}>Resume</button>
              : <button className="btn quiet" onClick={() => act(`/paper/sessions/${id}/pause`)}>Pause</button>}
            <button className="btn danger" onClick={() => setConfirm("stop")}>Stop</button>
          </div>
        ) : operator ? <button className="btn quiet" onClick={() => setConfirm("reset")}>Reset paper portfolio</button> : null}>
        {pf.data ? (
          <div className="stats" style={{ margin: "-14px -16px" }}>
            <Stat label="Starting capital" value={rupees(pf.data.starting_capital)} />
            <Stat label="Available balance" value={rupees(pf.data.available_balance)} sub={`${rupees(pf.data.margin_blocked)} blocked as margin`} />
            <Stat label="Equity" value={rupees(pf.data.equity)} tone={signClass(pf.data.equity - pf.data.starting_capital)} />
            <Stat label="Realised P&L" value={rupees(pf.data.realized_pnl)} tone={signClass(pf.data.realized_pnl)} sub="after costs" />
            <Stat label="Unrealised P&L" value={rupees(pf.data.unrealized_pnl)} tone={signClass(pf.data.unrealized_pnl)} />
          </div>
        ) : null}
        {s?.reconciliation && !s.reconciliation.consistent && <p className="neg" role="alert" style={{ marginTop: 20 }}>Reconciliation issues: {s.reconciliation.issues.join("; ")}</p>}
        {s?.error && <p className="neg" role="alert">{s.error}</p>}
        {err && <p className="neg" role="alert">{err}</p>}
        {(pf.data?.snapshots.length ?? 0) > 1 && <div style={{ marginTop: 24 }}><EquityCurve points={pf.data!.snapshots.map((p) => ({ time: p.time, value: p.equity }))} height={180} /></div>}
      </Panel>
      <Panel title="Open positions" flush>
        {open.length === 0 ? <p className="state">No open positions.</p> : (
          <table className="data">
            <thead><tr><th>Trade</th><th>Side</th><th className="num">Qty</th><th>Entry (IST)</th><th className="num">Entry</th><th className="num">Initial SL</th><th className="num">Current SL</th><th className="num">Targets</th><th className="num">Unrealised</th></tr></thead>
            <tbody>{open.map((t) => <tr key={t.id}><td>{t.trade_ref}</td><td><Dir d={t.direction} /></td><td className="num">{t.quantity}</td><td>{fmtDateTime(t.entry_time)}</td><td className="num">{num(t.entry_price)}</td><td className="num">{num(t.initial_sl)}</td><td className="num">{num(t.current_sl)}</td><td className="num">{t.targets.map((x) => num(x)).join(" / ")}</td><td className={`num ${signClass(t.unrealized_pnl)}`}>{rupees(t.unrealized_pnl)}</td></tr>)}</tbody>
          </table>
        )}
      </Panel>
      <Panel title="Closed trades" hint={`${closed.length} trades`} flush>
        {closed.length === 0 ? <p className="state">No closed trades yet.</p> : (
          <div className="table-wrap" style={{ maxHeight: 320 }}>
            <table className="data">
              <thead><tr><th>Trade</th><th>Side</th><th>Entry (IST)</th><th>Exit (IST)</th><th className="num">Entry</th><th className="num">Exit</th><th className="num">Realised P&L</th></tr></thead>
              <tbody>{closed.map((t) => <tr key={t.id}><td>{t.trade_ref}</td><td><Dir d={t.direction} /></td><td>{fmtDateTime(t.entry_time)}</td><td>{fmtDateTime(t.exit_time)}</td><td className="num">{num(t.entry_price)}</td><td className="num">{num(t.exit_price)}</td><td className={`num ${signClass(t.realized_pnl)}`}>{rupees(t.realized_pnl)}</td></tr>)}</tbody>
            </table>
          </div>
        )}
      </Panel>
      <Panel title="Trade events" flush>
        <Q q={events} what="events" empty={(d) => d.length === 0}>
          {(list) => (
            <ul className="timeline" style={{ maxHeight: 320, overflow: "auto" }}>
              {list.slice(-200).reverse().map((e) => <li key={e.id}><span>{fmtDateTime(e.time)}</span><span>{e.trade_ref} {EVENT_LABEL[e.type] ?? e.type}</span><span className="muted">{describe(e.type, e.payload)}</span></li>)}
            </ul>
          )}
        </Q>
      </Panel>
      <ConfirmDialog open={confirm === "stop"} title="Stop this session" body="Open positions are closed at the last processed close and the session ends. Its history is kept." phrase="STOP" action="Stop session" danger onConfirm={() => act(`/paper/sessions/${id}/stop`)} onClose={() => setConfirm(null)} error={err} />
      <ConfirmDialog open={confirm === "reset"} title="Reset paper trading" body="Every active paper session is stopped and archived. Trades, events and the audit history are kept." phrase="RESET PAPER" action="Reset" danger onConfirm={(p) => act("/paper/reset", { confirmation: p })} onClose={() => setConfirm(null)} error={err} />
    </div>
  );
}

const EVENT_LABEL: Record<string, string> = { SIMULATED_ENTRY: "entered", SL_UPDATED: "stop moved", TARGET_REACHED: "target reached", SIMULATED_EXIT: "exited" };

function describe(type: string, p: Record<string, unknown>): string {
  const n = (k: string) => num(p[k] as number);
  switch (type) {
    case "SIMULATED_ENTRY": return `${p.direction === 1 ? "Long" : "Short"} ${p.quantity} at ${n("price")}, stop ${n("initial_sl")}`;
    case "SL_UPDATED": return `Stop ${n("previous")} → ${n("new")} (${p.method})`;
    case "TARGET_REACHED": return `Target ${p.target} at ${n("price")}`;
    case "SIMULATED_EXIT": return `${p.partial ? "Partial exit" : "Exit"} at ${n("price")} (${String(p.reason).replaceAll("_", " ")}), ${rupees(p.net_pnl as number)}`;
    default: return "";
  }
}
