# Implementation status and acceptance report — pass 3

**Date:** 29 November 2026.

**Scope:** development phases 1–8: the complete backend, paper trading (replay and live), and the React dashboard.

Pass 3 added:

- the dashboard: eight pages, the always-visible mode band, sign-in, charts with indicator overlays and panes, pattern boundaries, necklines and breakout arrows, candlestick markers, a chart replay slider, per-trade replay, live updates over WebSockets, and CSV/JSON report export;
- parameter validation as a worker job (`POST /backtests/validation`: train/validate/test splits or rolling walk-forward) with its own form and results view;
- `GET /system/whoami` for sign-in;
- the frontend Docker image (nginx serving the app and proxying `/api` and `/ws`) and its compose service; the backend port is now published on loopback only;
- frontend tests and a browser end-to-end check.

**Next:** phase 9 (final integration and acceptance).

## Test results

```
backend   310 passed in about 2.5 minutes  (pytest 9.1.1, Python 3.13, PostgreSQL 16.15)
          line coverage 95 %               (pytest-cov over backend/app)
          ruff: all checks passed          (E, F, W, B rule sets)
frontend  16 passed                        (vitest 3, React Testing Library, jsdom)
          tsc --noEmit clean; production build 3.6 s
e2e       passed                           (Chromium via Playwright against uvicorn + worker + PostgreSQL + nginx config)
```

| Frontend suite | Tests | Covers |
|---|---|---|
| `ModeBand.test.tsx` | 3 | Mode and "real-money orders: off" shown; switch sent only after the typed phrase, with the operator token; a refusal is shown; viewers get no switch |
| `ConfirmDialog.test.tsx` | 2 | Button enabled only on the exact phrase (case-sensitive); server error shown |
| `Login.test.tsx` | 2 | Role taken from the server; token never in localStorage, sessionStorage or cookies; rejected token explained |
| `useStream.test.tsx` | 4 | Token in the first message, never the URL; out-of-order and repeated sequences dropped; resume with `after=`; backoff 1 s → 30 s; stop on 4401 |
| `Signals.test.tsx` | 2 | Levels, R:R and the linked paper trade's trailing stop in the table; explanation, quality disclaimer and evidence on selection; empty state |
| `api.test.ts` | 2 | Query building; 401 signs out and surfaces the server's message |
| `Backtesting.test.ts` | 1 | Parameter-grid parsing |

`frontend/e2e/smoke.py` signs in, queues a backtest from the form, waits for the worker's completion to arrive over `/ws/v1/backtests/{id}` and render, checks that the token is in neither browser storage nor any WebSocket URL, and opens all eight pages checking for API errors.

### Dashboard review

Every page was screenshotted at 1440 px and the Overview and Market pages at 390 px (phone), and reviewed. Fixes from that review: tables and stat grids no longer push the page wider than a phone screen; segmented controls wrap instead of breaking words; the market chart opens on the latest 300 candles with IST date ticks; pattern names were removed from the chart (they overlapped) in favour of breakout arrows and the Patterns page; data age reads "2 days" rather than "2945 min"; trade-event labels read as words.

| Suite | Tests | Covers |
|---|---|---|
| `test_config_and_safety.py` | 23 | Flag validation, incompatible configurations, real-order guard on 7 SDK order calls, static scan, secret redaction, Candle model |
| `test_calendar_data.py` | 14 | Weekends, holidays, special sessions, dated session hours, validator reasons, resampling, gaps, 14-session readiness |
| `test_live_adapters.py` | 11 | Candle builder (completion, duplicates, reconnect replay, partial bars), stream adapter, Kite provider chunking, retries, rate limit, auth |
| `test_indicators.py` | 18 | Against TA-Lib and Wilder's worked example; VWAP session reset; pivots; NaN and warm-up handling |
| `test_strategies.py` | 42 | Every signal of all 16 strategies re-checked against an independent statement of its rule; HOLD on short history; parameter validation |
| `test_no_lookahead.py` | 37 | Prefix invariance for 19 indicators and 16 strategies (including a garbage-future check); pivot confirmation timing |
| `test_patterns.py` | 47 | All 20 detectors on hand-drawn shapes; mirror symmetry; exact double-bottom lifecycle; intrabar spike ≠ breakout; near misses; invalidation and expiry; live feed = replay |
| `test_candlesticks.py` | 28 | All 12 patterns; reflected twins; trend context; near misses; thresholds; causality |
| `test_aggregator.py` | 15 | The specification's own example; conflict; correlated strategies counted once; trigger and window; filters; full-pipeline causality |
| `test_risk.py` | 18 | Spec SL formula; every SL and trailing method; invalid SL rejection; never-loosen property over 300 random paths; sizing; charges |
| `test_backtest.py` | 21 | Next-bar entries; duplicate signals; gap-invalidated SL; exact overnight-gap P&L; intraday square-off; ambiguous bars and lower-timeframe resolution; entry methods; metrics by hand; reproducibility; no look-ahead |
| `test_walk_forward.py` | 5 | Coverage reporting, unavailable splits, test-data tampering leaves the selection unchanged, robustness verdict, chronological folds |
| `test_database.py` | 9 | Migration round-trip and drift check (22 tables), append-only audit, dedupe and revision conflicts, restart persistence, gap recovery, mode audit |
| `test_api.py` | 11 | Auth roles, mode switch, secret scan, import, market endpoints, patterns and signals pipeline (idempotent), strategy versions, queue → worker → results → WebSocket, failure recording, WebSocket auth and resume |
| `test_paper.py` | 8 | Replay equals the core simulation trade for trade; restart every 137 candles equals one run; pause blocks entries but keeps managing positions; stop; 14-session gate; reset keeps history; live pipeline with re-sent candles and events (mandatory test 7); failed batch rolls back cleanly; chunk boundary on a short session |
| `test_kite_service.py` | 2 | Login → connect → sync → expiry → disconnect with the SDK network layer faked; worker crash recovery |

### Mandatory correctness tests (spec section 23)

| # | Test | Result |
|---|---|---|
| 1 | No future candles in historical decisions | Pass (indicators, strategies, patterns, aggregator, backtest engine) |
| 2 | No duplicate trades for one signal | Pass |
| 3 | No unfavourable stop-loss movement | Pass (property test and engine output) |
| 4 | No entry from an incomplete candle | Pass (builder, ingestion, next-bar fills) |
| 5 | No entry with invalid initial SL | Pass |
| 6 | No pattern breakout before candle completion | Pass |
| 7 | No repeated execution after WebSocket reconnection | Pass (ticks, candles and even re-sent entry events) |
| 8 | No incorrect P&L across overnight gaps | Pass (exact to the rupee) |
| 9 | No look-ahead from centred pivots | Pass |
| 10 | No parameter leakage from test data | Pass |
| 11 | No weekend counted as a session | Pass |
| 12 | No exchange holiday counted as a session | Pass |
| 13 | 14 completed sessions checked before LIVE signals | Pass |
| 14 | Insufficient warm-up handled safely | Pass |
| 15 | No real-money order execution functionality | Pass |

## Second independent review (phase 7)

A fresh reviewer probed the paper engine. The save/restore round-trip held across 540 configurations, restarting every candle, with zero differences. It found three real defects and two minor ones. All are fixed, and the serious ones have regression tests:

| Defect | Severity | Fix |
|---|---|---|
| A live engine kept in memory drifted from the database after a failed batch, so later events for that position were silently dropped | High | Each batch rebuilds from the saved state under the session's row lock; test with an injected failure |
| Candles recovered into the past shifted positions in an engine kept in memory | High | Same rebuild, which re-indexes by timestamp |
| A replay chunk ending on a short session's last candle carried an intraday position overnight | Medium | The market frame spans the whole stored range; analysis still sees only past candles; test |
| Partial-exit P&L was stored rounded, so reconciliation could raise false alarms | Low | Exact amounts stored |
| Simulation events grew without bound in long live sessions | Low | Cleared once persisted |

The live pipeline start is now guarded by a lock, so two concurrent requests cannot start two pipelines.

## Independent review

A separate review agent, given the code but not my conclusions, probed:

- look-ahead;
- fills and P&L;
- the real-order boundary;
- data integrity.

It confirmed the look-ahead, safety and cost logic. It found six defects, each reproduced with a script. All six are fixed and covered by new regression tests:

| Defect | Severity | Fix |
|---|---|---|
| With 5m data supplied, targets reached *after* the stop in the same candle were still credited (a break-even trade showed +₹15,000) | High | Lower-timeframe bars are replayed in order; targets count only until the stop |
| Intraday positions could be held into, and squared off at, the closing-auction print; entries could fill there | Medium-high | Auction-window bars excluded from simulation; square-off keyed to the continuous-session end |
| Partial target exits ignored lot size | Medium | Partial exits rounded down to whole lots |
| Walk-forward drawdown ignored starting capital, so a first loss showed as 0 % drawdown | Medium | Realised equity rebuilt per bar from starting capital |
| A "mixed" vote (opposite candlesticks on one bar) was overwritten by the previous direction | Low-medium | Mixed is now carried as mixed; candlestick combination no longer depends on column order |
| The live candle builder missed gaps spanning a session boundary | Low | Gap scan covers every session between bars |

## End-to-end run outside the test harness

The container commands were run as separate processes against PostgreSQL 16:

1. `alembic upgrade head` on an empty database.
2. `uvicorn app.main:create_app --factory`, then `python -m app.worker`.
3. Over HTTP: imported 1,924 candles per index (no rejections, no incomplete sessions).
4. Generated signals: 253 patterns and 135 candlestick detections.
5. Queued a backtest. The worker completed it with 18 per-source breakdowns, while `/system/health` kept answering in about 3 ms.
6. Sent SIGTERM to the worker: it exited cleanly.

`docker compose config` validates the compose file. Images were **not built** here, because Docker Hub is blocked from this environment.

## Final acceptance checklist (spec section 29)

| Item | State |
|---|---|
| NIFTY historical data imports | ✅ |
| BANKNIFTY historical data imports | ✅ |
| CSV validation works | ✅ |
| Kite market-data integration works when configured and authorised | ⚠️ Implemented with the official SDK and tested with fakes. Not run against the live Kite service (no credentials here). |
| Live candle building works | ✅ (unit and adapter level) |
| Historical session memory works | ✅ |
| At least 14 completed trading sessions retained | ✅ |
| Weekends and holidays handled correctly | ✅ (2026 verified; see limitations) |
| All 16 strategies execute independently | ✅ |
| All 20 chart pattern detectors work | ✅ |
| All 12+ candlestick detectors work | ✅ |
| Indicators calculate correctly | ✅ |
| Pattern boundaries drawn / necklines displayed | ✅ Market analysis and Patterns pages |
| Breakouts confirmed correctly | ✅ |
| Signals include explanations | ✅ |
| Entry calculation, initial SL, multiple targets, dynamic SL, breakeven | ✅ |
| Stop-loss invariants hold | ✅ |
| Invalid risk configurations rejected | ✅ |
| Historical backtests execute | ✅ |
| Costs and slippage configurable | ✅ |
| Performance metrics calculated | ✅ |
| Equity curve displayed | ✅ Backtesting and Reports pages |
| Drawdown calculated | ✅ |
| Trade replay works | ✅ Per-trade replay (entry, exits, trailed stop, targets) and a chart replay slider |
| No look-ahead bias detected | ✅ |
| Results reproducible | ✅ |
| TEST and LIVE flags work | ✅ |
| Kite market-data connectivity | ⚠️ As above |
| Live signal generation; automatic simulated trades; virtual positions; trailing SL; exits; P&L | ✅ (tested with a fake Kite ticker) |
| WebSocket dashboard updates | ✅ Backtest progress, paper events, signals and market events; verified end to end in a browser |
| Events persisted | ✅ |
| All eight frontend pages, charts, overlays, configuration UI | ✅ |
| System health visible | ✅ Overview page and the mode band |
| No real-money order submission functionality | ✅ |
| Credentials protected | ✅ |
| No duplicate paper entries | ✅ |
| No future-data leakage | ✅ |
| No incomplete-candle confirmation | ✅ |
| All important actions audited | ✅ (mode, pause, config, imports, Kite, backtests) |

## Not implemented in this pass

| Feature | Reason / plan |
|---|---|
| Phase 9: final integration and acceptance | Next pass |
| Live paper trading against the real Kite feed | Built and tested with a fake ticker; needs your Kite credentials, run on your machine (this environment cannot reach api.kite.trade) |
| Building the Docker images | Docker Hub is blocked here. Both Dockerfiles, the compose file and the nginx configuration were checked natively instead |

## Known limitations

1. **Exchange calendar** is verified for **2026** only.
   - Earlier years are accepted for research but flagged unverified, so whole-day gaps in them cannot be detected exactly.
   - **2027 must be added before 1 January 2027**, or LIVE readiness will (deliberately) refuse.
2. **Session hours from 7 December 2026** come from a Zerodha bulletin about the revised closing auction. Confirm them against the NSE circular before relying on them.
3. **Index volume** does not exist for NIFTY or BANKNIFTY, so the two volume strategies and volume confirmation are inactive unless you supply a proxy.
4. **Costs** model trading the index through futures at the index price; the futures basis is ignored. Rates were read on 29 Nov 2026 and change over time.
5. **Kite** has not been exercised against the live service. The Kite historical API's per-request day caps come from a staff forum answer, not the official documentation.
6. **Dashboard authentication** uses two static bearer tokens (viewer, operator), not per-user accounts.
7. **Indicators** are recalculated in full for each completed candle (milliseconds at these sizes) rather than with incremental calculators. They are never recalculated per tick.
8. **Docker images** were not built in this environment.
9. **Muhurat and Budget-day** special sessions count as trading sessions in the 14-session memory. This is a design choice; it can be made configurable if you prefer to exclude them.
10. **Dashboard fonts** load from Google Fonts; offline, the browser falls back to system fonts.
11. **Parameter validation** tunes strategy parameters only. Risk settings (stop multiple, targets) are fixed by the base configuration; run separate validations to compare them.

## Sources used for exchange and provider facts

- NSE 2026 trading holidays: https://nsearchives.nseindia.com/content/circulars/FAOP71777.pdf
- 15 Jan 2026 closure: https://nsearchives.nseindia.com/content/circulars/CMTR72260.pdf
- 1 Feb 2026 Budget session: https://nsearchives.nseindia.com/content/circulars/CMTR72349.pdf
- 8 Nov 2026 Muhurat session: https://nsearchives.nseindia.com/content/circulars/CMTR76941.pdf
- Closing Auction Session from 3 Aug 2026: https://www.nseindia.in/static/products-services/closing-auction-session
- Revised CAS from 7 Dec 2026: https://zerodha.com/marketintel/bulletin/461085/changes-to-closing-auction-session-cas-from-december-7-2026
- Kite exceptions and rate limits: https://kite.trade/docs/connect/v3/exceptions/
- Kite historical candles: https://kite.trade/docs/connect/v3/historical/
- Kite per-request day caps (staff answer): https://kite.trade/forum/discussion/3105/historical-api-frequency-and-limit-on-number-of-candles-fetched
- Index volume is zero on Kite: https://kite.trade/forum/discussion/15587/historical-data-does-not-return-volume
- Brokerage and statutory charges: https://zerodha.com/charges/
