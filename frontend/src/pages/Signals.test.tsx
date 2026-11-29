import { beforeEach, describe, expect, it } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Signals } from "./Signals";
import { useSession } from "../store/session";
import { mockFetch } from "../test/fetchMock";
import { renderWithClient } from "../test/render";

const SIGNAL = {
  id: 2462, instrument: "NIFTY", timeframe: "15m", source: "AGGREGATE", time: "2026-11-27T13:15:00+05:30",
  action: "BUY", direction: "LONG", decision: "BULLISH RESEARCH SIGNAL", reference_price: 27139.41,
  initial_sl: 26996.14, targets: [27282.68, 27425.96, 27569.23], quality_score: 85.3,
  quality_note: "Quality score measures how well the setup matches configured rules. It is not a probability of profit.",
  reasons: ["breakout bullish: STR-12", "trend regime bullish"], conflicts: [],
  evidence: [{ kind: "breakout", ref: "STR-12", direction: "LONG", details: { name: "Volume Breakout" } }],
};

describe("Signals page", () => {
  beforeEach(() => useSession.getState().signIn("v", "viewer"));

  it("lists signals with levels, the trailing stop of the linked paper trade and the explanation", async () => {
    const calls = mockFetch({
      "/strategies": [],
      "/signals": [SIGNAL],
      "/signals/2462": SIGNAL,
      "/paper/positions": [{ signal_id: 2462, current_sl: 27050.5 }],
    });
    renderWithClient(<Signals />);
    const row = (await screen.findByText("Combined")).closest("tr")!;
    const cells = within(row);
    expect(cells.getByText("27,139.41")).toBeInTheDocument();
    expect(cells.getByText("26,996.14")).toBeInTheDocument();
    expect(await cells.findByText("27,050.50")).toBeInTheDocument();
    expect(cells.getByText("1.0/2.0/3.0")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/signals")).toBeTruthy();

    await userEvent.click(row);
    expect(await screen.findByText("BULLISH RESEARCH SIGNAL")).toBeInTheDocument();
    expect(screen.getByText(/not a probability of profit/)).toBeInTheDocument();
    expect(screen.getByText("Volume Breakout")).toBeInTheDocument();
  });

  it("shows an empty state", async () => {
    mockFetch({ "/strategies": [], "/signals": [], "/paper/positions": [] });
    renderWithClient(<Signals />);
    expect(await screen.findByText(/No signals/i)).toBeInTheDocument();
  });
});
