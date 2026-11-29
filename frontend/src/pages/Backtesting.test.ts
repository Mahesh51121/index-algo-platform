import { describe, expect, it } from "vitest";
import { parseGrid, PRESETS } from "./Backtesting";

describe("parseGrid", () => {
  it("reads one parameter per line with typed values", () => {
    expect(parseGrid("fast: 5, 9\nslow: 21\nuse_ema: true, false\nmode: close\n\nbad line")).toEqual({
      fast: [5, 9], slow: [21], use_ema: [true, false], mode: ["close"],
    });
  });
});

describe("PRESETS", () => {
  it("covers the four setups that passed both halves, on NIFTY Jul-Nov 2026, max 4 trades a day", () => {
    const sources = PRESETS.slice(0, 4).map((p) => [p.values.signal_source, p.values.rr]);
    expect(sources).toEqual([["STR-08", "1.5, 3"], ["STR-13", "3"], ["STR-02", "3"], ["STR-13", "1.5, 3"]]);
    for (const p of PRESETS) {
      expect(p.values).toMatchObject({ instrument: "NIFTY", start: "2026-07-01", end: "2026-11-27", max_trades_per_day: 4 });
    }
  });
});
