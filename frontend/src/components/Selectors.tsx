import { INSTRUMENTS, TIMEFRAMES } from "../types/api";
import { useSession } from "../store/session";

const LABEL = { NIFTY: "NIFTY 50", BANKNIFTY: "NIFTY Bank" } as const;

export function InstrumentTimeframe() {
  const { instrument, timeframe, setInstrument, setTimeframe } = useSession();
  return (
    <div className="toolbar">
      <div className="seg" role="group" aria-label="Instrument">
        {INSTRUMENTS.map((i) => (
          <button key={i} type="button" aria-pressed={instrument === i} onClick={() => setInstrument(i)}>{LABEL[i]}</button>
        ))}
      </div>
      <div className="seg" role="group" aria-label="Timeframe">
        {TIMEFRAMES.map((t) => (
          <button key={t} type="button" aria-pressed={timeframe === t} onClick={() => setTimeframe(t)}>{t}</button>
        ))}
      </div>
    </div>
  );
}
