import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ModeBand } from "./ModeBand";
import { useSession } from "../store/session";
import { mockFetch } from "../test/fetchMock";
import { renderWithClient } from "../test/render";

const MODE = { mode: "TEST", paused: false, real_money_execution: false, switch_confirmations: { TEST: "SWITCH TO TEST", LIVE: "SWITCH TO LIVE" } };
const base = {
  "/system/mode": MODE,
  "/providers/kite/status": { enabled: false, state: "disabled", authenticated: false },
  "/market/status": { market_open: false, series: [{ instrument: "NIFTY", timeframe: "15m", age_minutes: 2945 }] },
};

describe("ModeBand", () => {
  beforeEach(() => useSession.getState().signIn("op", "operator"));

  it("shows the mode and that real-money orders are off", async () => {
    mockFetch(base);
    renderWithClient(<ModeBand />);
    expect(await screen.findByText("TEST — historical research")).toBeInTheDocument();
    expect(screen.getByText("Real-money orders: off")).toBeInTheDocument();
    expect(await screen.findByText("Latest candle 2 days old")).toBeInTheDocument();
  });

  it("sends the switch only with the typed confirmation and reports refusals", async () => {
    const calls = mockFetch({ ...base, "POST /system/mode": () => ({ status: 409, body: { detail: "LIVE mode needs KITE_API_KEY" } }) });
    renderWithClient(<ModeBand />);
    await userEvent.click(await screen.findByRole("button", { name: "Switch to LIVE" }));
    const submit = screen.getAllByRole("button", { name: "Switch to LIVE" }).at(-1)!;
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Confirmation phrase"), "SWITCH TO LIVE");
    await userEvent.click(submit);
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("LIVE mode needs KITE_API_KEY"));
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ mode: "LIVE", confirmation: "SWITCH TO LIVE" });
    expect(post?.auth).toBe("Bearer op");
  });

  it("hides the switch from viewers", async () => {
    useSession.getState().signIn("v", "viewer");
    mockFetch(base);
    renderWithClient(<ModeBand />);
    await screen.findByText("TEST — historical research");
    expect(screen.queryByRole("button", { name: /Switch to/ })).toBeNull();
  });
});
