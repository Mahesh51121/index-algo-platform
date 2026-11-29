import type { ReactNode } from "react";

export function Panel({ title, hint, actions, children, flush, className = "" }: {
  title: ReactNode; hint?: ReactNode; actions?: ReactNode; children: ReactNode; flush?: boolean; className?: string;
}) {
  return (
    <section className={`panel ${className}`}>
      <header>
        <h2>{title}</h2>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline" }}>
          {hint && <span className="hint">{hint}</span>}
          {actions}
        </div>
      </header>
      <div className={`body ${flush ? "flush" : ""}`}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return (
    <div className="stat">
      <div className="label">{label}</div>
      <div className={`value ${tone ?? ""}`}>{value}</div>
      {sub && <div className="sub">{sub}</div>}
    </div>
  );
}

export function Dir({ d }: { d: string }) {
  const label = { LONG: "Long", SHORT: "Short", NEUTRAL: "Neutral", BUY: "Buy", SELL: "Sell", HOLD: "Hold" }[d] ?? d;
  return <span className={`dir ${d}`}>{label}</span>;
}

export function PageHead({ title, children, actions }: { title: string; children?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {children && <p>{children}</p>}
      </div>
      {actions}
    </div>
  );
}
