import { create } from "zustand";
import type { Instrument, Timeframe } from "../types/api";

/** Client state. The dashboard token lives in memory only (never in browser storage);
 * Kite credentials never reach the browser at all. */
interface SessionState {
  token: string | null;
  role: "viewer" | "operator" | null;
  instrument: Instrument;
  timeframe: Timeframe;
  signIn: (token: string, role: "viewer" | "operator") => void;
  signOut: () => void;
  setInstrument: (i: Instrument) => void;
  setTimeframe: (t: Timeframe) => void;
}

export const useSession = create<SessionState>((set) => ({
  token: null,
  role: null,
  instrument: "NIFTY",
  timeframe: "15m",
  signIn: (token, role) => set({ token, role }),
  signOut: () => set({ token: null, role: null }),
  setInstrument: (instrument) => set({ instrument }),
  setTimeframe: (timeframe) => set({ timeframe }),
}));
