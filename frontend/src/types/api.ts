export type Instrument = "NIFTY" | "BANKNIFTY";
export type Timeframe = "5m" | "15m" | "1h" | "1d";
export type Direction = "LONG" | "SHORT" | "NEUTRAL";
export const INSTRUMENTS: Instrument[] = ["NIFTY", "BANKNIFTY"];
export const TIMEFRAMES: Timeframe[] = ["5m", "15m", "1h", "1d"];

export interface Candle { time: string; time_ist: string; open: number; high: number; low: number; close: number; volume: number | null; }
export interface Mode { mode: "TEST" | "LIVE"; paused: boolean; real_money_execution: false; switch_confirmations: Record<string, string>; }
export interface Readiness { ready: boolean; required_sessions: number; complete_sessions: number; warmup_required_bars: number; available_bars: number; reasons: string[]; }
export interface SeriesStatus { instrument: Instrument; timeframe: Timeframe; candles: number; last_candle: string | null; complete_sessions_stored: number; age_minutes: number | null; live_ready: boolean; readiness: Readiness; }
export interface MarketStatus { market_open: boolean; today_session: { open: string; close: string; kind: string } | null; series: SeriesStatus[]; }
export interface KiteStatus { enabled: boolean; state: string; authenticated?: boolean; session_expired?: boolean; last_error?: string | null; last_catch_up?: { time: string; series: Record<string, { inserted?: number; still_missing?: number; error?: string }> } | null; }
export interface TradeLogRow {
  id: number; trade_ref: string | null; session_id: number; session_name: string; session_kind: "live" | "replay";
  instrument: Instrument; timeframe: Timeframe; source: string; signal_id: number | null; direction: Direction; status: "OPEN" | "CLOSED";
  quantity: number; entry_time: string | null; entry_price: number | null; initial_sl: number; current_sl: number; targets: number[];
  exit_time: string | null; exit_price: number | null; exit_reasons: string[]; realized_pnl: number; unrealized_pnl: number; simulated: true;
}
export interface TradeLog { summary: { trades: number; open: number; closed: number; wins: number; losses: number; win_rate: number | null; realized_pnl: number; unrealized_pnl: number }; trades: TradeLogRow[]; }
export interface Strategy { id: string; name: string; family: string; description: string; entry_rules: string; exit_rules: string; stop_logic: string; params: Record<string, number | boolean | string>; timeframes: Timeframe[]; requires_volume: boolean; requires_benchmark: boolean; warmup_bars: number; configs: { instrument: Instrument; timeframe: Timeframe; enabled: boolean; params: Record<string, unknown> }[]; }
export interface Signal { id: number; instrument: Instrument; timeframe: Timeframe; source: string; time: string; action: "BUY" | "SELL" | "HOLD"; direction: Direction; decision: string; reference_price: number; initial_sl: number | null; targets: number[]; quality_score: number | null; quality_note: string; reasons: string[]; conflicts: string[]; evidence?: { kind: string; ref: string; direction: string; details: Record<string, unknown> }[]; }
export interface PatternLine { name: string; points: { time: string; price: number }[]; }
export interface Pattern { id: number; pattern_id: string; pattern_name: string; key: string; timeframe: Timeframe; status: string; direction: Direction; start_time: string; detection_time: string; completion_time: string | null; breakout_time: string | null; boundary_high: number; boundary_low: number; neckline: number | null; invalidation_price: number; quality_score: number; evidence: Record<string, unknown>; lifecycle: { status: string; time: string; reason?: string }[]; lines: PatternLine[]; }
export interface Candlestick { name: string; direction: Direction; candle_time: string; evidence: Record<string, number>; }
export type Metrics = Record<string, number | null> & { monthly?: { period: string; net_pnl: number; return_pct: number }[]; yearly?: { period: string; net_pnl: number; return_pct: number }[] };
export interface BacktestSummary { job_id: string; status: string; progress: number; created_at: string; finished_at: string | null; error: string | null; warnings: string[]; config_hash: string; result_hash: string | null; instrument: Instrument; timeframe: Timeframe; signal_source: string; kind?: "backtest" | "validation"; metrics: Metrics | null; }
export interface BacktestDetail extends BacktestSummary { config: Record<string, unknown>; breakdown: Record<string, Metrics>; options_summary?: OptionsSummary | null; }
export interface OptionsSummary { total_trades: number; trades_per_day?: number; win_rate?: number; net_pnl?: number; gross_pnl?: number; total_charges?: number; avg_charges_per_trade?: number; profit_factor?: number | null; max_drawdown_pct?: number; return_pct?: number; avg_planned_rr_after_charges?: number | null; by_lots?: Record<string, { trades: number; wins: number; net_pnl: number }>; }
export interface OptionTrade { trade_ref: string; contract: string; kind: "CE" | "PE"; strike: number; expiry: string; confidence: number; lots: number; quantity: number; entry_time: string; exit_time: string; spot_entry: number; spot_exit: number; iv_entry_pct: number; premium_entry: number; premium_exit: number; exits: { time: string; lots: number; premium: number; reason: string | null }[]; gross_pnl: number; charges: Record<string, number>; net_pnl: number; planned_rr_after_charges: number | null; exit_reason: string; }
export interface OptionsView { note: string; summary: OptionsSummary; trades: OptionTrade[]; }
export interface Coverage { available: boolean; coverage: number | null; [k: string]: unknown; }
export interface ValidationReport {
  method: "splits" | "rolling"; objective: string; status: string;
  coverage?: Record<"training" | "validation" | "test", Coverage>;
  selection?: { selected: Record<string, Record<string, unknown>> | null; params_hash?: string; verdict: string; robustness: Record<string, number | null> | null; candidates: { params: Record<string, Record<string, unknown>>; train_score: number | null; validation_score: number | null; eligible: boolean }[] } | null;
  test?: { params_hash: string; metrics: Metrics } | null;
  folds?: { train: { start: string; end: string }; test: { start: string; end: string }; selected: Record<string, Record<string, unknown>> | null; in_sample_score: number | null; out_of_sample_score?: number | null; out_of_sample?: Metrics }[];
  out_of_sample_mean?: number | null; folds_positive?: number;
}
export interface Leg { time: string; price: number; quantity: number; reason: string; }
export interface BacktestTrade { trade_ref: string; source: string; direction: Direction; entry_time: string; exit_time: string; entry_price: number; exit_price: number; quantity: number; initial_sl: number; net_pnl: number; costs: number; r_multiple: number; exit_reason: string; legs: Leg[]; targets: number[]; sl_history: { previous: number; new: number; method: string }[]; }
export interface TradeEvent { sequence?: number; id?: number; type: string; trade_ref: string; time: string; payload: Record<string, unknown>; }
export interface CurvePoint { time: string; value: number; }
export interface Portfolio { starting_capital: number; cash: number; realized_pnl: number; unrealized_pnl: number; equity: number; margin_blocked: number; available_balance: number; open_positions: number; }
export interface PaperSession { id: number; name: string; kind: "replay" | "live"; mode: string; status: string; instrument: Instrument; timeframe: Timeframe; config_hash: string; source_backtest: string | null; replay_start: string | null; replay_end: string | null; last_bar_time: string | null; started_at: string; stopped_at: string | null; error: string | null; portfolio: Portfolio; reconciliation?: { consistent: boolean; issues: string[] }; }
export interface PaperTrade { id: number; session_id: number; signal_id: number | null; trade_ref: string; source: string; direction: Direction; status: string; quantity: number; entry_time: string; entry_price: number; initial_sl: number; current_sl: number; targets: number[]; exit_time: string | null; exit_price: number | null; realized_pnl: number; unrealized_pnl: number; }
export interface Envelope<T = Record<string, unknown>> { event_id: string; event_type: string; instrument: Instrument | null; timeframe: Timeframe | null; timestamp: string; sequence: number; payload: T; }
