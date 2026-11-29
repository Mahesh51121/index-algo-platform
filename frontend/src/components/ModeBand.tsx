import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useKite, useMarketStatus, useMode } from "../hooks/queries";
import { api, ApiError } from "../services/api";
import { useSession } from "../store/session";
import { ConfirmDialog } from "./ConfirmDialog";
import { age } from "../utils/format";

/** Always-visible operating mode. LIVE means live market data with simulated trades only. */
export function ModeBand() {
  const mode = useMode();
  const kite = useKite();
  const market = useMarketStatus();
  const role = useSession((s) => s.role);
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const current = mode.data?.mode;
  const target = current === "LIVE" ? "TEST" : "LIVE";
  const phrase = mode.data?.switch_confirmations[target] ?? `SWITCH TO ${target}`;
  const freshest = market.data?.series.filter((s) => s.age_minutes != null).sort((a, b) => (a.age_minutes ?? 0) - (b.age_minutes ?? 0))[0];

  const doSwitch = async () => {
    setError(null);
    try {
      await api("/system/mode", { method: "POST", body: { mode: target, confirmation: phrase } });
      setOpen(false);
      qc.invalidateQueries();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Mode switch failed");
    }
  };

  return (
    <div className={`band ${current === "LIVE" ? "live" : ""}`} role="banner" aria-live="polite">
      <span className="mode" data-testid="mode">
        {current === "LIVE" ? "LIVE — live data, simulated trades" : current === "TEST" ? "TEST — historical research" : "Mode unknown"}
      </span>
      <span className="facts">
        {mode.data?.paused && <span>Paused: no new signals</span>}
        <span>Kite {kite.data ? (kite.data.enabled ? kite.data.state : "not configured") : "…"}</span>
        <span>Market {market.data ? (market.data.market_open ? "open" : "closed") : "…"}</span>
        <span>Latest candle {freshest ? `${age(freshest.age_minutes)} old` : "none stored"}</span>
        <span>Real-money orders: off</span>
      </span>
      <span className="spacer" />
      {role === "operator" && current && (
        <button type="button" onClick={() => setOpen(true)}>Switch to {target}</button>
      )}
      <ConfirmDialog
        open={open} title={`Switch to ${target} mode`}
        body={target === "LIVE"
          ? "LIVE streams market data from Kite and runs paper trades on it. No real orders are ever placed. Kite must be configured."
          : "TEST works on stored history: backtests and replays."}
        phrase={phrase} action={`Switch to ${target}`} onConfirm={doSwitch}
        onClose={() => { setOpen(false); setError(null); }} error={error}
      />
    </div>
  );
}
