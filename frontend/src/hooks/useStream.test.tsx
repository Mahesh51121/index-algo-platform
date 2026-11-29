import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useStream } from "./useStream";
import { useSession } from "../store/session";
import type { Envelope } from "../types/api";

class FakeSocket {
  static all: FakeSocket[] = [];
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  closed = false;
  constructor(public url: string) { FakeSocket.all.push(this); }
  send(s: string) { this.sent.push(s); }
  close() { this.closed = true; }
  open() { this.onopen?.(); }
  push(m: Partial<Envelope>) { this.onmessage?.({ data: JSON.stringify({ event_id: "x", event_type: "SIGNAL", payload: {}, ...m }) }); }
  drop(code = 1006) { this.onclose?.({ code }); }
}
const factory = (u: string) => new FakeSocket(u) as unknown as WebSocket;

describe("useStream", () => {
  beforeEach(() => { FakeSocket.all = []; vi.useFakeTimers(); useSession.getState().signIn("tok", "viewer"); });
  afterEach(() => vi.useRealTimers());

  it("authenticates with the first message, never in the URL", () => {
    renderHook(() => useStream("/ws/v1/signals", { onMessage: () => {}, socketFactory: factory }));
    const s = FakeSocket.all[0];
    expect(s.url).not.toContain("tok");
    act(() => s.open());
    expect(JSON.parse(s.sent[0])).toEqual({ type: "auth", token: "tok" });
  });

  it("delivers in sequence, drops out-of-order messages and resumes after the last sequence", () => {
    const got: number[] = [];
    const stale: number[] = [];
    const { result } = renderHook(() => useStream("/ws/v1/signals", { onMessage: (m) => got.push(m.sequence), onOutOfOrder: (m) => stale.push(m.sequence), socketFactory: factory }));
    const s = FakeSocket.all[0];
    act(() => { s.open(); s.push({ event_type: "AUTHENTICATED", sequence: 0 }); });
    expect(result.current).toBe("open");
    act(() => { s.push({ sequence: 5 }); s.push({ sequence: 9 }); s.push({ sequence: 7 }); s.push({ sequence: 9 }); });
    expect(got).toEqual([5, 9]);
    expect(stale).toEqual([7, 9]);

    act(() => s.drop());
    expect(result.current).toBe("reconnecting");
    act(() => { vi.advanceTimersByTime(1000); });
    expect(FakeSocket.all[1].url).toContain("after=9");
  });

  it("backs off exponentially up to 30 seconds", () => {
    renderHook(() => useStream("/ws/v1/market", { onMessage: () => {}, socketFactory: factory }));
    const waits = [1000, 2000, 4000, 8000, 16000, 30000, 30000];
    for (const w of waits) {
      const before = FakeSocket.all.length;
      act(() => FakeSocket.all.at(-1)!.drop());
      act(() => { vi.advanceTimersByTime(w - 1); });
      expect(FakeSocket.all.length).toBe(before);
      act(() => { vi.advanceTimersByTime(1); });
      expect(FakeSocket.all.length).toBe(before + 1);
    }
  });

  it("stops on an authentication failure", () => {
    const { result } = renderHook(() => useStream("/ws/v1/paper", { onMessage: () => {}, socketFactory: factory }));
    act(() => FakeSocket.all[0].drop(4401));
    act(() => { vi.advanceTimersByTime(60_000); });
    expect(result.current).toBe("unauthorised");
    expect(FakeSocket.all.length).toBe(1);
  });
});
