import { useState } from "react";
import { Link } from "react-router-dom";
import { Panel, PageHead, Stat, Dir } from "../components/Panel";
import { Q } from "../components/States";
import { keys, useAction, useAllPaperPositions, useBacktests, useHealth, useKite, useMarketStatus, useMode, usePatternStats, useSignals, useStrategies, useSystemStatus } from "../hooks/queries";
import { api, ApiError } from "../services/api";
import { useSession } from "../store/session";
import { INSTRUMENTS, TIMEFRAMES, type Instrument, type Timeframe } from "../types/api";
import { fmtDateTime, num, pct, rupees, signClass } from "../utils/format";

export function Overview() {
  const mode = useMode();
  const status = useMarketStatus();
  const health = useHealth();
  const system = useSystemStatus();
  const strategies = useStrategies();
  const stats = usePatternStats();
  const signals = useSignals({ source: "AGGREGATE", actionable_only: true, limit: 8 });
  const positions = useAllPaperPositions();
  const backtests = useBacktests();
  const latestBt = backtests.data?.find((b) => b.status === "COMPLETED");
  const enabled = strategies.data?.filter((s) => s.configs.every((c) => c.enabled)).length;
  const unrealized = positions.data?.reduce((a, p) => a + p.unrealized_pnl, 0);

  return (
    <>
      <PageHead title="Overview">Where the data, signals, paper positions and system stand right now.</PageHead>
      <div className="grid" style={{ gap: 16 }}>
        <section className="panel">
          <div className="stats">
            <Stat label="Operating mode" value={mode.data?.mode ?? "…"} sub={mode.data?.paused ? "Paused" : "Running"} />
            <Stat label="System health" value={health.data?.status === "ok" ? "Healthy" : health.isError ? "Unreachable" : "…"} tone={health.isError ? "neg" : ""} sub={system.data ? `${system.data.backtests_in_queue} backtests queued` : undefined} />
            <Stat label="Market" value={status.data ? (status.data.market_open ? "Open" : "Closed") : "…"} sub={status.data?.today_session ? `Session ${status.data.today_session.kind}` : "No session today"} />
            <Stat label="Strategies enabled" value={enabled ?? "…"} sub="of 16" />
            <Stat label="Patterns detected" value={stats.data ? stats.data.reduce((a, s) => a + s.detected, 0) : "…"} sub={stats.data ? `${stats.data.reduce((a, s) => a + s.breakouts, 0)} confirmed breakouts` : undefined} />
            <Stat label="Open paper positions" value={positions.data?.length ?? "…"} sub={<span className={signClass(unrealized)}>{rupees(unrealized)} unrealised</span>} />
          </div>
        </section>

        <div className="grid cols-2">
          {(["NIFTY", "BANKNIFTY"] as Instrument[]).map((inst) => (
            <Panel key={inst} title={inst === "NIFTY" ? "NIFTY 50" : "NIFTY Bank"} hint="Stored history and LIVE readiness" flush>
              <Q q={status} what="market status">
                {(d) => (
                  <table className="data">
                    <thead><tr><th>Timeframe</th><th className="num">Candles</th><th>Latest candle</th><th className="num">Complete sessions</th><th>Ready for LIVE</th></tr></thead>
                    <tbody>
                      {d.series.filter((s) => s.instrument === inst).map((s) => (
                        <tr key={s.timeframe}>
                          <td>{s.timeframe}</td>
                          <td className="num">{s.candles.toLocaleString("en-IN")}</td>
                          <td>{fmtDateTime(s.last_candle)}</td>
                          <td className="num">{s.complete_sessions_stored}</td>
                          <td>{s.live_ready ? <span className="chip ok">Ready</span> : <span className="chip warn" title={s.readiness.reasons.join("\n")}>Not ready</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </Q>
            </Panel>
          ))}
        </div>

        <div className="grid cols-2">
          <Panel title="Latest research signals" actions={<Link to="/signals">All signals</Link>} flush>
            <Q q={signals} what="signals" empty={(d) => d.length === 0}>
              {(d) => (
                <table className="data">
                  <thead><tr><th>Time (IST)</th><th>Index</th><th>Signal</th><th className="num">Reference</th><th className="num">Quality</th></tr></thead>
                  <tbody>{d.map((s) => (
                    <tr key={s.id}><td>{fmtDateTime(s.time)}</td><td>{s.instrument} {s.timeframe}</td><td><Dir d={s.action} /></td><td className="num">{num(s.reference_price)}</td><td className="num">{s.quality_score ?? "—"}</td></tr>
                  ))}</tbody>
                </table>
              )}
            </Q>
          </Panel>
          <Panel title="Latest backtest" actions={<Link to="/backtesting">Backtesting</Link>}>
            {latestBt?.metrics ? (
              <div className="stats" style={{ margin: "-14px -16px" }}>
                <Stat label="Run" value={`${latestBt.instrument} ${latestBt.timeframe}`} sub={fmtDateTime(latestBt.finished_at)} />
                <Stat label="Trades" value={latestBt.metrics.total_trades} />
                <Stat label="Win rate" value={pct(latestBt.metrics.win_rate)} />
                <Stat label="Net P&L" value={rupees(latestBt.metrics.net_pnl)} tone={signClass(latestBt.metrics.net_pnl)} />
                <Stat label="Max drawdown" value={pct(latestBt.metrics.max_drawdown_pct)} tone="neg" />
                <Stat label="Profit factor" value={num(latestBt.metrics.profit_factor)} />
              </div>
            ) : <p className="muted">No completed backtest yet. Run one from the Backtesting page.</p>}
          </Panel>
        </div>
        <DataSources />
      </div>
    </>
  );
}

function DataSources() {
  const role = useSession((s) => s.role);
  const kite = useKite();
  const [inst, setInst] = useState<Instrument>("NIFTY");
  const [tf, setTf] = useState<Timeframe>("15m");
  const [file, setFile] = useState<File | null>(null);
  const [token, setToken] = useState("");
  const [days, setDays] = useState(60);
  const [message, setMessage] = useState<string | null>(null);
  const refresh = [keys.status, keys.kite, ["candles"]];
  const run = useAction(async (fn: () => Promise<string>) => setMessage(await fn()), refresh);
  const go = (fn: () => Promise<string>) => run.mutate(fn, { onError: (e) => setMessage(e instanceof ApiError ? e.message : "Request failed") });
  const operator = role === "operator";

  return (
    <div className="grid cols-2">
      <Panel title="Import history from CSV" hint="Columns: timestamp, open, high, low, close, volume (IST bar open times)">
        <div className="toolbar">
          <label className="field">Index<select value={inst} onChange={(e) => setInst(e.target.value as Instrument)}>{INSTRUMENTS.map((i) => <option key={i}>{i}</option>)}</select></label>
          <label className="field">Timeframe<select value={tf} onChange={(e) => setTf(e.target.value as Timeframe)}>{TIMEFRAMES.map((t) => <option key={t}>{t}</option>)}</select></label>
          <label className="field">File<input type="file" accept=".csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
          <button className="btn" disabled={!operator || !file || run.isPending} onClick={() => go(async () => {
            const form = new FormData();
            form.append("file", file!); form.append("instrument", inst); form.append("timeframe", tf);
            const r = await api<{ accepted: number; inserted: number; rejected: Record<string, number> }>("/market/import", { method: "POST", form });
            const rej = Object.entries(r.rejected).map(([k, v]) => `${v} ${k.replaceAll("_", " ")}`).join(", ");
            return `Imported ${r.inserted} new candles (${r.accepted} valid)${rej ? `; rejected: ${rej}` : ""}.`;
          })}>Import CSV</button>
        </div>
        {!operator && <p className="muted" style={{ marginTop: 8 }}>Sign in with the operator token to import data.</p>}
      </Panel>
      <Panel title="Zerodha Kite" hint={kite.data ? `Status: ${kite.data.enabled ? kite.data.state : "not configured on the server"}` : undefined}>
        {kite.data && !kite.data.enabled ? (
          <p className="muted">Set KITE_DATA_PROVIDER_ENABLED, KITE_API_KEY and KITE_API_SECRET in the server's .env file and restart the backend. Credentials stay on the server.</p>
        ) : (
          <div className="grid" style={{ gap: 10 }}>
            <div className="toolbar">
              <button className="btn quiet" disabled={!operator} onClick={() => go(async () => {
                const r = await api<{ login_url: string }>("/providers/kite/login-url");
                window.open(r.login_url, "_blank", "noopener");
                return "Log in to Kite in the new tab. When it says \u201cConnected to Kite\u201d, close it; this page updates by itself.";
              })}>Log in to Kite</button>
              <label className="field">Or paste a request_token<input value={token} onChange={(e) => setToken(e.target.value)} /></label>
              <button className="btn" disabled={!operator || !token} onClick={() => go(async () => {
                await api("/providers/kite/connect", { method: "POST", body: { request_token: token } });
                setToken("");
                return "Connected to Kite.";
              })}>Connect</button>
              <button className="btn quiet" disabled={!operator} onClick={() => go(async () => { await api("/providers/kite/disconnect", { method: "POST" }); return "Disconnected."; })}>Disconnect</button>
            </div>
            <p className="muted" style={{ fontSize: 12 }}>
              Redirect URL to set in your Kite developer app: <code>{`${window.location.origin}/api/v1/providers/kite/callback`}</code>.
              Kite sessions end every morning, so log in once each trading day.
            </p>
            {kite.data?.last_catch_up && (
              <p className="muted" style={{ fontSize: 12 }}>
                After the last login ({fmtDateTime(kite.data.last_catch_up.time)}), missed history was fetched for{" "}
                {Object.entries(kite.data.last_catch_up.series).map(([k, v]) => v.error ? `${k.replace(":", " ")} (failed: ${v.error})` : `${k.replace(":", " ")} (${v.inserted} new)`).join(", ") || "no series yet"}.
              </p>
            )}
            <div className="toolbar">
              <label className="field">Index<select value={inst} onChange={(e) => setInst(e.target.value as Instrument)}>{INSTRUMENTS.map((i) => <option key={i}>{i}</option>)}</select></label>
              <label className="field">Timeframe<select value={tf} onChange={(e) => setTf(e.target.value as Timeframe)}>{TIMEFRAMES.map((t) => <option key={t}>{t}</option>)}</select></label>
              <label className="field">Days<input type="number" min={1} max={2000} value={days} onChange={(e) => setDays(Number(e.target.value))} /></label>
              <button className="btn" disabled={!operator || kite.data?.state !== "connected"} onClick={() => go(async () => {
                const r = await api<{ inserted: number; recovery: { recovered: string[]; still_missing: string[] } }>("/providers/kite/sync", { method: "POST", body: { instrument: inst, timeframe: tf, days } });
                return `Fetched ${r.inserted} new candles. Recovered ${r.recovery.recovered.length} sessions; ${r.recovery.still_missing.length} still incomplete.`;
              })}>Sync history</button>
            </div>
          </div>
        )}
      </Panel>
      {message && <p className="notice span-2" role="status">{message}</p>}
    </div>
  );
}
