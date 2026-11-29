# High-level design

## 1. Purpose and hard boundary

This is an **educational research and paper-trading platform** for the NIFTY 50 and NIFTY Bank indices. It imports and stores market data, analyses it with indicators, strategies and pattern detectors, combines the evidence into explained research signals, simulates trades in backtests, and paper trades on replayed or live data. A React dashboard presents all of it.

It never sends a real order. The boundary is enforced three ways:

1. **No code path.** No module calls a broker order function. A static test scans the whole codebase for the SDK's order methods.
2. **Runtime guard.** The Kite client is wrapped by `ReadOnlyKiteConnect`. It refuses every HTTP route except the login, the instrument list and historical candles, before any request leaves the process.
3. **Configuration.** `BROKER_ORDER_EXECUTION_ENABLED=true` makes startup fail.

## 2. Architecture

A modular monolith. Packages have one-way dependencies, so each can later become a separate service.

```mermaid
flowchart LR
  subgraph Sources
    CSV[CSV files]
    KH[Kite historical API]
    KW[Kite WebSocket ticks]
  end
  subgraph Data["data/"]
    V[validator]
    CB[candle_builder]
    CAL[calendar + session_manager]
    ING[ingestion]
    MEM[memory_store]
  end
  subgraph Analysis
    IND[indicators/]
    STR[strategies/ x16]
    PAT[patterns/ x20 + candlesticks x12]
    AGG[signals/ aggregator]
  end
  subgraph Simulation
    RISK[risk/]
    BT[backtesting/]
    PAPER[paper/ engine]
  end
  DB[(PostgreSQL 16)]
  API[FastAPI REST + WebSockets]
  WK[Worker process]
  UI["React dashboard"]

  CSV --> V
  KH --> V
  KW --> CB --> V
  V --> ING --> DB
  CAL --> V
  CAL --> MEM
  DB --> IND --> STR --> AGG
  DB --> PAT --> AGG
  AGG --> RISK --> BT
  RISK --> PAPER
  BT --> DB
  API <--> DB
  WK --> BT
  UI <--> API
```

### Dependency rules

- `indicators`, `strategies`, `patterns` and `signals` are **pure**: candle frames in, frames and objects out. No database, no network.
- `risk` and `backtesting` depend on analysis outputs only.
- `data/providers` is the only package that talks to Kite. Nothing in the simulation path imports it.
- `database` is reached only through `repository.py`. All SQL goes through parameterised SQLAlchemy statements.
- `api` and `worker` are thin shells around `services.py`.

## 3. Processes and deployment

```mermaid
flowchart TB
  subgraph compose["docker compose"]
    PG[(postgres:16<br/>volume pgdata)]
    MIG[migrate<br/>alembic upgrade head]
    BE[backend<br/>uvicorn app.main]
    WK[worker<br/>python -m app.worker]
    RD[(redis<br/>optional profile)]
    FE[frontend<br/>nginx: static app,<br/>proxies /api and /ws]
  end
  Browser -- HTTP(S) / WS(S) --> FE
  FE --> BE
  MIG --> PG
  BE --> PG
  WK --> PG
  BE -. Kite login / history .-> Kite[(Zerodha Kite)]
```

- **The API never runs a backtest.** `POST /backtests` writes a QUEUED row and returns a job id. The worker claims jobs with `SELECT … FOR UPDATE SKIP LOCKED`, so several workers can run safely. Progress is written to the run row and streamed over `/ws/v1/backtests/{id}`.
- **Safe shutdown.** On SIGTERM the worker finishes its current job and exits; compose allows 10 minutes. Jobs left RUNNING by a crash are re-queued when the worker starts.
- **Live pipeline in the API process.** It runs inside the API process because that process holds the Kite session: Kite WebSocket → candle builders → queue → storage → live paper sessions. Replay paper sessions run on the worker.
- **Dashboard.** nginx serves the built React app and proxies `/api` and `/ws` to the backend, so the browser talks to one origin. The backend port is bound to the host's loopback only.
- **PostgreSQL is the only durable store.** Redis is optional and holds nothing that must survive.

## 4. Operating modes

| | TEST | LIVE |
|---|---|---|
| Data | Stored history (CSV or Kite history) | Kite WebSocket, plus history for warm-up |
| Analysis | Same code | Same code, run when each candle completes |
| Trades | Backtest simulation; paper replay of stored history | Live paper simulation |
| Real orders | Never | Never |

- **Mutually exclusive.** The modes are validated by the settings model.
- **Explicit switching.** Switching requires the exact phrase `SWITCH TO LIVE` or `SWITCH TO TEST`, and the whole configuration is re-validated for the target mode.
- **Audited.** Every switch, refused attempts included, goes to the append-only audit log.
- **Boot mode.** The environment decides the mode at boot. If it differs from the last stored mode, that is recorded; it never changes silently.

LIVE signal generation is gated by a **readiness check**. The last 14 *completed trading sessions* (from the exchange calendar) must each have every required candle, and enough bars must exist to warm up every enabled indicator. The check fails closed.

## 5. Data and time model

- **Timestamps.** Stored in UTC; a candle's timestamp is its **open** time. Responses include IST equivalents.
- **Calendar.** The exchange calendar is a dated rule set:
  - official holiday list;
  - special sessions (Budget day, Muhurat);
  - continuous-session hours that changed with NSE's closing auction on 3 Aug 2026 and again on 7 Dec 2026.

  Each session has a **required** continuous window, where missing candles are gaps, and an **optional** closing-auction window. Candles there are stored if a provider sends them, never reported missing, and never used for entries.
- **Historical years** without a verified calendar are accepted for research and flagged "unverified". LIVE readiness refuses uncovered years.
- **Completed candles only.** Candles are immutable once stored; a conflicting revision is logged and the stored value kept. A still-forming candle is never stored, never signals, and is never synthesised to fill a gap.
- **Index volume.** An index is not traded, so its volume is not real traded volume. Kite reports 0, which is stored as *unavailable*. Volume-based logic switches itself off rather than producing numbers that look meaningful.

## 6. Analysis pipeline

For each completed candle `t`, every component reads only bars `≤ t`. This is proven by prefix tests: output for bar `t` must not change when later bars are added, or replaced with garbage.

1. **Indicators.** 19 named indicators, cached per frame.
2. **Strategies.** 16 classes behind `BaseStrategy`. Each produces BUY/SELL/HOLD with an explanation and an invalidation level.
3. **Chart patterns.**
   - Swing pivots exist only after their confirmation bars.
   - A zig-zag of confirmed pivots feeds 20 geometric detectors.
   - The `PatternScanner` runs each pattern's lifecycle: DETECTED → FORMING → COMPLETED → BREAKOUT_CONFIRMED → INVALIDATED / EXPIRED.
   - The scanner is incremental: feeding one candle at a time (LIVE) equals one full replay (TEST).
4. **Candlesticks.** 12 detectors with configurable thresholds and trend context.
5. **Aggregation.**
   - Sources vote by family: trend, breakout, mean reversion, VWAP, relative strength, chart pattern, candlestick. Correlated strategies count once.
   - Pattern breakouts on the same bar collapse into one vote.
   - Results are a bullish or bearish research signal, a **conflict (no new simulated entry)**, filtered, or no signal.
   - Regime, volatility and volume act as context filters.
   - A quality score describes rule agreement. It is **not a probability of profit**.

## 7. Simulation

- **Shared risk engine:** entry method, initial stop (ATR, swing, strategy invalidation, Supertrend or the spec's combined formula), R-multiple targets with partial exits, six trailing methods with a never-loosen invariant, sizing and pre-trade limits.
- **Backtester:** bar by bar.
  - Orders placed at a candle's close fill on a later candle.
  - Gaps fill at the open.
  - If a candle touches both stop and target, the stop is assumed first unless lower-timeframe data proves otherwise.
  - Intraday positions are squared off at the session end; swing positions carry overnight gaps.
  - Costs use a sourced Zerodha futures preset that can be overridden.
- **Validation:** fixed chronological splits (2021–23 / 2024 / 2025–26) and rolling walk-forward. The test split is removed before parameter selection runs, and the result carries a robustness verdict.

## 8. Security

- **Kite credentials** live only in backend environment variables. They are never returned, logged (redaction filter) or sent to the browser.
- **Dashboard API:** bearer tokens with two roles. Viewer reads; operator changes state.
- **WebSockets** authenticate with the first message, so tokens never appear in URLs or proxy logs.
- **Audit log:** a database trigger rejects UPDATE, DELETE and TRUNCATE.
- **Containers** run as a non-root user.

## 9. Dashboard

| Page | Shows | Main endpoints |
|---|---|---|
| Overview | Health, data per series, LIVE readiness and reasons, CSV import, Kite connect and sync, latest signals, paper summary, audit | `/system/*`, `/market/status`, `/market/import`, `/providers/kite/*` |
| Market analysis | Candles with EMA/SMA/VWAP/Bollinger/Supertrend overlays, RSI/MACD/ATR panes, confirmed pattern breakouts with boundaries and necklines, candlestick markers, replay slider | `/market/candles`, `/market/indicators`, `/patterns/detected`, `/patterns/candlesticks`, `/signals` |
| Strategies | Rules, parameters, versioned configuration, latest signal and backtest performance | `/strategies*` |
| Patterns | Catalogue, detections with lifecycle and evidence, a chart of one detection, statistics | `/patterns*` |
| Signals | Combined and individual signals with entry reference, initial and trailing SL, targets, R:R, quality, reasons and evidence | `/signals*`, `/paper/positions` |
| Trade log | Every paper trade across sessions with exit reasons and totals; CSV export | `/paper/trade-log` |
| Paper trading | Sessions, controls (pause, resume, stop, reset with typed confirmation), portfolio, positions, trades, event timeline | `/paper/*`, `/ws/v1/paper` |
| Backtesting | Configuration form, run queue with live progress, metrics, equity and drawdown, trades and replay; parameter validation | `/backtests*`, `/ws/v1/backtests/{id}` |
| Reports | Metrics, monthly table, per-source breakdown, pattern statistics, TEST vs paper, CSV and JSON export | `/backtests/*`, `/patterns/statistics`, `/reports/test-vs-paper` |

- **State.** React Query holds server data and refetches on WebSocket events; Zustand holds the session token, role and selected index and timeframe.
- **Kite login.** The Kite app's redirect URL points at `/api/v1/providers/kite/callback`. The login URL handed to an operator carries a one-time state, and the callback exchanges a request token only with a matching state. After each login the backend fills missed history and restarts the live feed.
- **Token.** The dashboard token is typed in at sign-in and kept in memory only, never in browser storage. Kite credentials never reach the browser.
- **Roles.** Viewers see everything but every action button is disabled; the backend enforces the same rule.

## 10. Scaling notes

- Pattern scanning costs about 1.3 ms per bar. Five years of 5-minute data (about 94,000 bars) scans in about 2 minutes on the worker.
- A full backtest with 18 per-source breakdowns over about 3,000 bars takes about 12 seconds.
- Indicators are recomputed per completed candle, never per tick. Stateful incremental calculators are a possible later optimisation; the cost here is milliseconds.
