import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TradeLog } from "./TradeLog";
import { useSession } from "../store/session";
import { mockFetch } from "../test/fetchMock";
import { renderWithClient } from "../test/render";

const row = (over: object) => ({
  id: 1, trade_ref: "T00001", session_id: 3, session_name: "live NIFTY 15m", session_kind: "live", instrument: "NIFTY", timeframe: "15m",
  source: "AGGREGATE", signal_id: 9, direction: "LONG", status: "CLOSED", quantity: 75, entry_time: "2026-11-27T04:00:00Z", entry_price: 26100,
  initial_sl: 26000, current_sl: 26150, targets: [26200, 26300], exit_time: "2026-11-27T06:00:00Z", exit_price: 26150,
  exit_reasons: ["target_1", "stop"], realized_pnl: 5200.5, unrealized_pnl: 0, simulated: true, ...over,
});

describe("Trade log", () => {
  beforeEach(() => useSession.getState().signIn("v", "viewer"));

  it("lists trades across sessions with exit reasons and totals, and filters through the API", async () => {
    const calls = mockFetch({
      "/paper/trade-log": () => ({ body: {
        summary: { trades: 2, open: 1, closed: 1, wins: 1, losses: 0, win_rate: 1, realized_pnl: 5200.5, unrealized_pnl: -300 },
        trades: [row({ id: 2, trade_ref: "T00002", status: "OPEN", exit_time: null, exit_price: null, exit_reasons: [], realized_pnl: 0, unrealized_pnl: -300 }), row({})],
      } }),
    });
    renderWithClient(<TradeLog />);
    expect(await screen.findByText("T00001")).toBeInTheDocument();
    expect(screen.getByText(/no order was sent to a broker/)).toBeInTheDocument();
    const closed = screen.getByText("T00001").closest("tr")!;
    expect(within(closed).getByText("Target 1, Stop-loss (initial or trailed)")).toBeInTheDocument();
    expect(within(screen.getByText("T00002").closest("tr")!).getByText("unrealised")).toBeInTheDocument();
    expect(screen.getByText("1 won, 0 lost")).toBeInTheDocument();

    await userEvent.selectOptions(screen.getByLabelText("Session type"), "live");
    await waitFor(() => expect(calls.some((c) => c.path === "/paper/trade-log" && c.query.includes("kind=live"))).toBe(true));
  });

  it("shows an empty state", async () => {
    mockFetch({ "/paper/trade-log": { summary: { trades: 0, open: 0, closed: 0, wins: 0, losses: 0, win_rate: null, realized_pnl: 0, unrealized_pnl: 0 }, trades: [] } });
    renderWithClient(<TradeLog />);
    expect(await screen.findByText(/No trades yet/)).toBeInTheDocument();
  });
});
