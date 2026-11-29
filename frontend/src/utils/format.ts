const IST = "Asia/Kolkata";
const dt = new Intl.DateTimeFormat("en-IN", { timeZone: IST, day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
const d = new Intl.DateTimeFormat("en-IN", { timeZone: IST, day: "2-digit", month: "short", year: "numeric" });
const t = new Intl.DateTimeFormat("en-IN", { timeZone: IST, hour: "2-digit", minute: "2-digit", hour12: false });

export const fmtDateTime = (iso?: string | null) => (iso ? dt.format(new Date(iso)) : "—");
export const fmtDate = (iso?: string | null) => (iso ? d.format(new Date(iso)) : "—");
export const fmtTime = (iso?: string | null) => (iso ? t.format(new Date(iso)) : "—");
export const istTime = (sec: number) => dt.format(new Date(sec * 1000));
export const istTick = (sec: number, daily: boolean) => (daily ? d : t).format(new Date(sec * 1000));

export function num(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
export function rupees(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const s = Math.abs(v).toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits });
  return `${v < 0 ? "−" : ""}₹${s}`;
}
export function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}
export const signClass = (v: number | null | undefined) => (v == null || v === 0 ? "" : v > 0 ? "pos" : "neg");
export const toSec = (iso: string) => Math.floor(new Date(iso).getTime() / 1000);

export function age(minutes: number | null | undefined): string {
  if (minutes == null) return "—";
  if (minutes < 90) return `${Math.round(minutes)} min`;
  if (minutes < 48 * 60) return `${Math.round(minutes / 60)} h`;
  return `${Math.round(minutes / 1440)} days`;
}
