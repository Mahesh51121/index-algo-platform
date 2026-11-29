import { Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmtDate, rupees } from "../utils/format";

const axis = { stroke: "var(--ink-faint)", fontSize: 11 };

export function EquityCurve({ points, height = 220 }: { points: { time: string; value: number }[]; height?: number }) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={points} margin={{ top: 8, right: 12, bottom: 0, left: 8 }}>
        <CartesianGrid stroke="var(--rule-soft)" vertical={false} />
        <XAxis dataKey="time" tickFormatter={fmtDate} {...axis} minTickGap={48} />
        <YAxis tickFormatter={(v) => rupees(v)} {...axis} width={86} domain={["auto", "auto"]} />
        <Tooltip labelFormatter={(l) => fmtDate(String(l))} formatter={(v: number) => rupees(v)} contentStyle={{ background: "var(--panel)", border: "1px solid var(--rule)" }} />
        <Line type="linear" dataKey="value" name="Equity" stroke="var(--ink)" dot={false} strokeWidth={1.5} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}

export function DrawdownCurve({ points, height = 140 }: { points: { time: string; value: number }[]; height?: number }) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <AreaChart data={points} margin={{ top: 4, right: 12, bottom: 0, left: 8 }}>
        <CartesianGrid stroke="var(--rule-soft)" vertical={false} />
        <XAxis dataKey="time" tickFormatter={fmtDate} {...axis} minTickGap={48} />
        <YAxis tickFormatter={(v) => rupees(v)} {...axis} width={86} />
        <Tooltip labelFormatter={(l) => fmtDate(String(l))} formatter={(v: number) => rupees(v)} contentStyle={{ background: "var(--panel)", border: "1px solid var(--rule)" }} />
        <Area type="linear" dataKey="value" name="Drawdown" stroke="var(--short)" fill="var(--short-tint)" isAnimationActive={false} />
      </AreaChart>
    </ResponsiveContainer>
  );
}

/** Signed bars: positive in the long colour, negative in the short colour. */
export function SignedBars({ data, x, y, height = 220, format = (v: number) => rupees(v) }: {
  data: Record<string, string | number>[]; x: string; y: string; height?: number; format?: (v: number) => string;
}) {
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 8 }}>
        <CartesianGrid stroke="var(--rule-soft)" vertical={false} />
        <XAxis dataKey={x} {...axis} interval="preserveStartEnd" />
        <YAxis tickFormatter={format} {...axis} width={86} />
        <ReferenceLine y={0} stroke="var(--rule)" />
        <Tooltip formatter={(v: number) => format(v)} contentStyle={{ background: "var(--panel)", border: "1px solid var(--rule)" }} cursor={{ fill: "var(--rule-soft)" }} />
        <Bar dataKey={y} isAnimationActive={false}>
          {data.map((d, i) => <Cell key={i} fill={Number(d[y]) >= 0 ? "var(--long)" : "var(--short)"} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}
