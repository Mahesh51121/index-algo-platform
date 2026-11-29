import { describe, expect, it } from "vitest";
import { parseGrid } from "./Backtesting";

describe("parseGrid", () => {
  it("reads one parameter per line with typed values", () => {
    expect(parseGrid("fast: 5, 9\nslow: 21\nuse_ema: true, false\nmode: close\n\nbad line")).toEqual({
      fast: [5, 9], slow: [21], use_ema: [true, false], mode: ["close"],
    });
  });
});
