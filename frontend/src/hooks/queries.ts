import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../services/api";
import type * as T from "../types/api";

export const keys = {
  mode: ["mode"], status: ["market-status"], kite: ["kite"], system: ["system-status"],
};

export const useMode = () => useQuery({ queryKey: keys.mode, queryFn: () => api<T.Mode>("/system/mode"), refetchInterval: 15_000 });
export const useMarketStatus = () => useQuery({ queryKey: keys.status, queryFn: () => api<T.MarketStatus>("/market/status"), refetchInterval: 30_000 });
export const useKite = () => useQuery({ queryKey: keys.kite, queryFn: () => api<T.KiteStatus>("/providers/kite/status"), refetchInterval: 30_000 });
export const useSystemStatus = () => useQuery({ queryKey: keys.system, queryFn: () => api<{ database: string; counts: Record<string, number>; backtests_in_queue: number }>("/system/status"), refetchInterval: 30_000 });
export const useHealth = () => useQuery({ queryKey: ["health"], queryFn: () => api<{ status: string; time: string }>("/system/health"), refetchInterval: 30_000 });

export const useCandles = (instrument: T.Instrument, timeframe: T.Timeframe, limit = 1500) =>
  useQuery({ queryKey: ["candles", instrument, timeframe, limit], queryFn: () => api<{ candles: T.Candle[]; sources: string[] }>("/market/candles", { query: { instrument, timeframe, limit } }) });

export const useIndicators = (instrument: T.Instrument, timeframe: T.Timeframe, names: string[], limit = 1500) =>
  useQuery({
    queryKey: ["indicators", instrument, timeframe, names.join(","), limit],
    queryFn: () => api<{ times: string[]; indicators: Record<string, { columns: Record<string, (number | null)[]> }> }>("/market/indicators", { query: { instrument, timeframe, names, limit } }),
    enabled: names.length > 0,
  });

export const useStrategies = () => useQuery({ queryKey: ["strategies"], queryFn: () => api<T.Strategy[]>("/strategies") });
export const useSignals = (query: Record<string, string | number | boolean | undefined>) =>
  useQuery({ queryKey: ["signals", query], queryFn: () => api<T.Signal[]>("/signals", { query }) });
export const useSignal = (id: number | null) => useQuery({ queryKey: ["signal", id], queryFn: () => api<T.Signal>(`/signals/${id}`), enabled: id != null });
export const usePatterns = (query: Record<string, string | number | undefined>) =>
  useQuery({ queryKey: ["patterns", query], queryFn: () => api<T.Pattern[]>("/patterns/detected", { query }) });
export const useCandlesticks = (instrument: T.Instrument, timeframe: T.Timeframe) =>
  useQuery({ queryKey: ["candlesticks", instrument, timeframe], queryFn: () => api<T.Candlestick[]>("/patterns/candlesticks", { query: { instrument, timeframe, limit: 2000 } }) });
export const usePatternCatalogue = () => useQuery({ queryKey: ["pattern-catalogue"], queryFn: () => api<{ chart_patterns: { id: string; name: string; group: string }[]; candlesticks: { name: string; direction: string }[] }>("/patterns") });
export const usePatternStats = (instrument?: T.Instrument) => useQuery({ queryKey: ["pattern-stats", instrument], queryFn: () => api<{ pattern_id: string; pattern_name: string; detected: number; breakouts: number; invalidated: number; breakout_rate: number | null; average_quality: number | null }[]>("/patterns/statistics", { query: { instrument } }) });

export const useBacktests = () => useQuery({ queryKey: ["backtests"], queryFn: () => api<T.BacktestSummary[]>("/backtests"), refetchInterval: (q) => (q.state.data?.some((b) => b.status === "QUEUED" || b.status === "RUNNING") ? 2000 : false) });
export const useBacktest = (id: string | null) => useQuery({ queryKey: ["backtest", id], queryFn: () => api<T.BacktestDetail>(`/backtests/${id}`), enabled: !!id });
export const useBacktestTrades = (id: string | null) => useQuery({ queryKey: ["backtest-trades", id], queryFn: () => api<T.BacktestTrade[]>(`/backtests/${id}/trades`), enabled: !!id });
export const useBacktestOptions = (id: string | null) => useQuery({ queryKey: ["backtest-options", id], queryFn: () => api<T.OptionsView>(`/backtests/${id}/options`), enabled: !!id, retry: false });
export const useBacktestEquity =(id: string | null) => useQuery({ queryKey: ["backtest-equity", id], queryFn: () => api<{ equity: T.CurvePoint[]; drawdown: T.CurvePoint[] }>(`/backtests/${id}/equity`), enabled: !!id });
export const useBacktestEvents = (id: string | null, tradeRef: string | null) =>
  useQuery({ queryKey: ["backtest-events", id, tradeRef], queryFn: () => api<T.TradeEvent[]>(`/backtests/${id}/events`, { query: { trade_ref: tradeRef ?? undefined } }), enabled: !!id && !!tradeRef });

export const usePaperSessions = () => useQuery({ queryKey: ["paper-sessions"], queryFn: () => api<T.PaperSession[]>("/paper/sessions"), refetchInterval: (q) => (q.state.data?.some((s) => ["QUEUED", "RUNNING"].includes(s.status)) ? 3000 : false) });
export const usePaperSession = (id: number | null) => useQuery({ queryKey: ["paper-session", id], queryFn: () => api<T.PaperSession>(`/paper/sessions/${id}`), enabled: id != null });
export const usePaperTrades = (id: number | null) => useQuery({ queryKey: ["paper-trades", id], queryFn: () => api<T.PaperTrade[]>("/paper/trades", { query: { session_id: id ?? undefined } }), enabled: id != null });
export const usePaperPortfolio = (id: number | null) => useQuery({ queryKey: ["paper-portfolio", id], queryFn: () => api<T.Portfolio & { snapshots: { time: string; equity: number }[] }>("/paper/portfolio", { query: { session_id: id ?? undefined } }), enabled: id != null });
export const usePaperEvents = (id: number | null) => useQuery({ queryKey: ["paper-events", id], queryFn: () => api<T.TradeEvent[]>(`/paper/sessions/${id}/events`), enabled: id != null });
export const useAllPaperPositions = () => useQuery({ queryKey: ["paper-positions"], queryFn: () => api<T.PaperTrade[]>("/paper/positions"), refetchInterval: 15_000 });

/** POST/PATCH/DELETE helper that refreshes the listed query keys afterwards. */
export function useAction<TBody, TOut = unknown>(fn: (body: TBody) => Promise<TOut>, invalidate: unknown[][] = []) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => invalidate.forEach((k) => qc.invalidateQueries({ queryKey: k })),
  });
}

export const useTradeLog = (query: Record<string, string | undefined>) =>
  useQuery({ queryKey: ["trade-log", query], queryFn: () => api<T.TradeLog>("/paper/trade-log", { query }), refetchInterval: 30_000 });
