# REST API reference

- **Base URL:** `/api/v1`. The interactive documentation is at `/docs` on a running backend, and the full schema is in [`openapi.json`](openapi.json).
- **Authentication:** `Authorization: Bearer <token>`.
  - `API_VIEWER_TOKEN` gives read access (GET).
  - `API_OPERATOR_TOKEN` gives everything, including POST, PATCH and DELETE.
  - Missing or wrong token: **401**. Viewer token on an operator route: **403**.
- **Errors:** `{"detail": "..."}`. 409 means the request conflicts with the current state (paused, no data, provider disabled). 422 means validation failed.
- **Times:** ISO 8601. Stored and accepted in UTC (any offset is accepted). Candle responses also give `time_ist`.

No endpoint returns Kite credentials or dashboard tokens; a test scans responses to confirm this.

## System

| Method & path | Role | Purpose |
|---|---|---|
| `GET /system/health` | none | Liveness: `{"status":"ok","time":…}` |
| `GET /system/mode` | viewer | Current mode, paused flag, the confirmation phrases; `real_money_execution` is always false |
| `POST /system/mode` | operator | `{"mode":"LIVE","confirmation":"SWITCH TO LIVE"}`. 409 if the phrase is wrong or the configuration is invalid for that mode. Audited either way. |
| `POST /system/pause` | operator | Stop creating new signals (and, in Phase 7, paper entries) |
| `POST /system/resume` | operator | `{"confirmation":"RESUME"}` |
| `GET /system/whoami` | viewer | `{"role":"viewer"|"operator"}` for the presented token; used by the dashboard sign-in |
| `GET /system/configuration` | viewer | Validated flags; secrets excluded |
| `GET /system/status` | viewer | Row counts, backtest queue, Kite status |
| `GET /system/audit?limit=` | viewer | Newest audit entries first |

## Market

| Method & path | Role | Purpose |
|---|---|---|
| `GET /market/instruments` | viewer | NIFTY and BANKNIFTY definitions |
| `GET /market/candles?instrument&timeframe&start&end&limit` | viewer | Stored complete candles |
| `POST /market/import` | operator | Multipart: `file` (CSV, ≤ 50 MB), `instrument`, `timeframe`, optional `source`. Returns `{received, accepted, inserted, unfinished_skipped, rejected:{reason:count}, conflicts, incomplete_sessions, warnings}`. |
| `GET /market/status` | viewer | Per instrument and timeframe: candle count, last candle, age, complete sessions stored, LIVE readiness with reasons; whether the market is open now |
| `GET /market/indicators?instrument&timeframe&names=…&start&end&limit` | viewer | Any of the 19 indicators; adds warm-up bars before `start` automatically |
| `GET /market/sessions?instrument&timeframe&limit` | viewer | Session memory: expected and actual candles, missing timestamps, OHLC summary |
| `GET /market/data-quality?instrument&limit` | viewer | Rejections, gaps, conflicting revisions |

**CSV format.** Columns `timestamp, open, high, low, close[, volume]`; `date` + `time` columns are also accepted. Naive times are read as IST. Each row's timestamp is the candle **open** time.

## Providers

| Method & path | Role | Purpose |
|---|---|---|
| `GET /providers/status` | viewer | CSV and Kite status |
| `GET /providers/kite/status` | viewer | `enabled, state, authenticated, session_expired, last_error` |
| `GET /providers/kite/login-url` | operator | Kite login URL (contains only the public API key) with a one-time `state` in `redirect_params`, valid for 10 minutes |
| `GET /providers/kite/callback?request_token&state` | none | The Kite app's redirect URL. Exchanges the token only when `state` matches one issued by `login-url` (one use). Returns a small HTML page; on success starts the catch-up below. |
| `POST /providers/kite/connect` | operator | `{"request_token": "..."}`, pasted by hand. Exchanged on the server; the token never reaches the browser. Also starts the catch-up. |
| `POST /providers/kite/disconnect` | operator | Drop the session |
| `POST /providers/kite/sync` | operator | `{"instrument","timeframe","days"}`: fetch history into session memory and recover gaps |

**After every Kite login** (callback or connect), a background task syncs the last 10 days for every index and timeframe that has Kite-sourced candles or a live paper session, then, in LIVE mode with a running or paused live session, restarts the live pipeline so its stream uses the new access token. The result appears as `last_catch_up` in `GET /providers/kite/status`.

## Strategies

| Method & path | Role | Purpose |
|---|---|---|
| `GET /strategies` | viewer | All 16, with rules, parameters, warm-up and stored configurations |
| `GET /strategies/{id}` | viewer | One strategy |
| `PATCH /strategies/{id}/config` | operator | `{"instrument","timeframe","enabled","params":{}}`. Validates and versions: the same parameters reuse the version number. Audited. |
| `POST /strategies/{id}/evaluate` | operator | Signal for the latest stored candle; persisted |
| `GET /strategies/{id}/performance` | viewer | This strategy's metrics from recent backtest breakdowns |

## Patterns

| Method & path | Role | Purpose |
|---|---|---|
| `GET /patterns` | viewer | Catalogue: 20 chart patterns, 12 candlesticks, lifecycle states |
| `POST /patterns/detect` | operator | Same as `/signals/generate`: scan stored candles, persist patterns, candlesticks and the last N signals |
| `GET /patterns/detected?instrument&timeframe&pattern_id&status&start&end&limit` | viewer | Detections, including lifecycle history and chart `lines` |
| `GET /patterns/candlesticks?instrument&timeframe&start&limit` | viewer | Candlestick detections |
| `GET /patterns/statistics?instrument` | viewer | Per pattern: detected, breakouts, invalidated, breakout rate, average quality |
| `GET /patterns/{detection_id}` | viewer | One detection |

## Signals

| Method & path | Role | Purpose |
|---|---|---|
| `GET /signals?instrument&timeframe&source&direction&start&end&actionable_only&limit` | viewer | `source=AGGREGATE` for combined research signals, `STR-xx` for individual ones |
| `GET /signals/latest` | viewer | Latest aggregate per instrument and timeframe |
| `GET /signals/conflicts` | viewer | Aggregate decisions of "CONFLICT — NO NEW SIMULATED ENTRY" |
| `POST /signals/generate` | operator | `{"instrument","timeframe","start?","end?","persist_last":1}`. Idempotent: re-running returns the same signal ids. 409 when paused or there is no data. |
| `GET /signals/{id}` | viewer | Signal with reasons, conflicts and one evidence row per voting source |

Every signal carries `quality_note`: the score measures rule agreement and **is not a probability of profit**.

## Backtests

| Method & path | Role | Purpose |
|---|---|---|
| `POST /backtests` | operator | Body is a `BacktestConfig` (below). Returns `202 {job_id, status:"QUEUED", config_hash}`. The worker runs it. |
| `GET /backtests?limit` | viewer | Runs with status, progress, hashes and overall metrics |
| `GET /backtests/{job_id}` | viewer | Configuration, overall metrics and per-source breakdown |
| `GET /backtests/{job_id}/trades` | viewer | Trades with exit legs, SL history, targets and costs |
| `GET /backtests/{job_id}/events?trade_ref` | viewer | Ordered event history for replay |
| `GET /backtests/{job_id}/equity` | viewer | Equity and drawdown curves |
| `DELETE /backtests/{job_id}` | operator | Not allowed while RUNNING; audited |
| `POST /backtests/validation` | operator | Body `{"base": BacktestConfig, "validation": ValidationSpec}` (below). Returns `202 {job_id, status:"QUEUED", kind:"validation"}`. The worker runs it; the report is at `breakdown.validation` of `GET /backtests/{job_id}`. |

Every run in `GET /backtests` carries `kind`: `backtest` or `validation`. A validation run has no trades or equity curve (those endpoints return 409) and cannot seed a paper session.

### ValidationSpec

```json
{
  "method": "splits",
  "grid": {"STR-01": {"fast": [5, 9, 13], "slow": [21, 34]}},
  "splits": {"training": {"start": "2021-01-01", "end": "2023-12-31"},
             "validation": {"start": "2024-01-01", "end": "2024-12-31"},
             "test": {"start": "2025-01-01", "end": "2026-12-31"}},
  "train_months": 12, "test_months": 3,
  "objective": "expectancy_r", "min_trades": 20, "warmup_bars": 600
}
```

- `method`: `splits` (choose on training, pick on validation, evaluate the frozen choice once on test) or `rolling` (choose on `train_months`, evaluate on the next `test_months`, repeat).
- `grid`: strategy ids to parameter value lists; at most 200 combinations. Unknown strategies, empty lists and duplicate values are rejected (422).
- `objective`: `expectancy_r` (average R), `net_pnl`, `profit_factor` or `sharpe`.
- Splits must be chronological and non-overlapping. A split without enough stored data is reported as unavailable and not evaluated.
- If the base `signal_source` is a single strategy, the grid must include it; pattern-only sources are refused because strategy parameters would not affect them.

### BacktestConfig (all fields optional)

```json
{
  "instrument": "NIFTY", "timeframe": "15m", "start": "2025-01-01", "end": "2025-12-31",
  "strategies": ["STR-01", "STR-05"], "strategy_params": {"STR-01": {"fast": 5}},
  "patterns": null, "candlesticks": null,
  "signal_source": "aggregate",
  "aggregation": {"window": 3, "min_confirmations": 2, "regime_filter": "penalize"},
  "risk": {
    "entry": {"method": "next_open"},
    "stop": {"method": "combined", "atr_multiple": 2.0, "buffer_atr": 0.1},
    "targets": {"rr": [1, 2, 3], "exit_fractions": [0.5, 0.25, 0.25]},
    "trailing": {"methods": ["breakeven", "chandelier"]},
    "sizing": {"risk_per_trade": 0.01, "lot_size": 1, "max_leverage": 5},
    "limits": {"max_open_positions": 1, "max_trades_per_day": 5, "daily_loss_limit_pct": 0.03}
  },
  "costs": {"preset": "zerodha_futures_2026", "slippage_bps": 1.0},
  "initial_capital": 1000000, "intraday_square_off": null,
  "use_strategy_exits": true, "opposite_signal": "exit",
  "per_source_breakdown": true, "intrabar_timeframe": "5m"
}
```

Field notes:

- `patterns`: `null` means all 20.
- `candlesticks`: `null` means all 12; `[]` turns them off.
- `signal_source`: `aggregate`, `STR-xx`, `patterns` or `candlesticks`.
- `intraday_square_off`: `null` means automatic (square off intraday for 5m/15m).
- `intrabar_timeframe`: stored lower-timeframe candles used to decide stop-versus-target order inside a bar.

## Example session

```bash
API=http://localhost:8000/api/v1; OP="Authorization: Bearer $API_OPERATOR_TOKEN"
curl -H "$OP" -F file=@NIFTY_15m.csv -F instrument=NIFTY -F timeframe=15m $API/market/import
curl -H "$OP" -H 'Content-Type: application/json' \
     -d '{"instrument":"NIFTY","timeframe":"15m","persist_last":20}' $API/signals/generate
JOB=$(curl -s -H "$OP" -H 'Content-Type: application/json' \
      -d '{"instrument":"NIFTY","timeframe":"15m"}' $API/backtests | jq -r .job_id)
curl -H "$OP" $API/backtests/$JOB
```

## Paper trading

| Method & path | Role | Purpose |
|---|---|---|
| `POST /paper/sessions` | operator | Start a session (body below). Replay sessions run on the worker; live sessions need LIVE mode and a connected Kite session. |
| `GET /paper/sessions?limit` | viewer | Sessions with status and portfolio |
| `GET /paper/sessions/{id}` | viewer | One session with its configuration and a reconciliation report (engine state vs database) |
| `POST /paper/sessions/{id}/pause` | operator | No new entries; open positions are still managed (stops, targets, trailing, square-off) |
| `POST /paper/sessions/{id}/resume` | operator | Resume entries |
| `POST /paper/sessions/{id}/stop` | operator | Close open positions at the last processed close and end the session |
| `GET /paper/positions?session_id` | viewer | Open positions: entry, quantity, initial SL, current SL, targets, unrealised P&L |
| `GET /paper/trades?session_id&status&limit` | viewer | All paper trades, open and closed |
| `GET /paper/sessions/{id}/events?trade_ref` | viewer | Trade-event timeline (entries, SL updates, targets, exits) |
| `GET /paper/trade-log?kind&status&instrument&start&end&limit` | viewer | Every paper trade across sessions, newest first, with session name and kind, exit reasons and P&L, plus `summary` (counts, win rate, realised and unrealised P&L) for the filtered set. `kind` is `live` or `replay`; `status` is `OPEN` or `CLOSED`. Each trade carries `simulated: true`. |
| `GET /paper/portfolio?session_id&snapshots` | viewer | Starting capital, cash, realised and unrealised P&L, equity, blocked margin, available balance, equity snapshots |
| `POST /paper/reset` | operator | `{"confirmation":"RESET PAPER"}`: stops and archives every active session as RESET. Trades, events and audit history are kept. |
| `GET /paper/live/status` | viewer | Live pipeline: stream state, data freshness, queue, counters |
| `GET /reports/test-vs-paper?session_id` | viewer | Paper metrics next to the metrics of the backtest it came from (or one with the same configuration hash) |

Session body:

```json
{"name": "Nov ORB", "kind": "replay", "from_backtest": "<job_id>",
 "replay_start": "2026-10-01T00:00:00+05:30", "replay_end": "2026-11-27T23:00:00+05:30"}
```

- Pass `config` (a BacktestConfig) instead of `from_backtest` to use a configuration directly. `from_backtest` loads the exact tested, hashed configuration.
- `kind: "replay"` runs only in TEST mode; `kind: "live"` runs only in LIVE mode.
- Entries are blocked, with a logged reason, until 14 complete sessions and enough warm-up history exist before the candle being processed.
