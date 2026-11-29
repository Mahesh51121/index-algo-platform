import { describe, expect, it } from "vitest";
import { api, ApiError, buildUrl } from "./api";
import { useSession } from "../store/session";
import { mockFetch } from "../test/fetchMock";

describe("api client", () => {
  it("builds query strings and skips empty values", () => {
    expect(buildUrl("/signals", { instrument: "NIFTY", timeframe: "", source: undefined, names: ["ema_21", "rsi_14"] }))
      .toBe("/api/v1/signals?instrument=NIFTY&names=ema_21&names=rsi_14");
  });

  it("signs out on 401 and surfaces the server's detail", async () => {
    useSession.getState().signIn("t", "viewer");
    mockFetch({ "/market/status": () => ({ status: 401, body: { detail: "Invalid token" } }) });
    await expect(api("/market/status")).rejects.toEqual(new ApiError(401, "Invalid token"));
    expect(useSession.getState().token).toBeNull();
  });
});
