# Requirements traceability matrix

Status of every requirement in the master specification, as of build pass 4 (29 Nov 2026: phases 1–9).

**Legend**

- **Done**: implemented, integrated and covered by automated tests.
- **Partial**: some of the requirement is built (the note says which part); the rest is scheduled.
- **Not started**: scheduled for a later pass.

"Phase 7" means paper trading and the live pipeline. "Phase 8" means the React dashboard. "Phase 9" means final integration and acceptance.

Test file names refer to `backend/tests/unit/` and `backend/tests/integration/`.

## 1–3. Scope, objective and technology

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 1.1 | HLD and LLD documents | Done | `docs/HLD.md`, `docs/LLD.md` |
| 1.2 | Python backend | Done | `backend/app/` |
| 1.3 | React frontend | Done | `frontend/`: React 19, Vite, TypeScript; eight pages |
| 1.4 | PostgreSQL database | Done | 22 tables; migration round-trip in `test_database.py` |
| 1.5 | Market data integration (CSV and Kite) | Done | `app/data/` |
| 1.6 | Technical indicator engine (19) | Done | `test_indicators.py` |
| 1.7 | 16 independent strategies | Done | `test_strategies.py` |
| 1.8 | 20 chart pattern detectors | Done | `test_patterns.py` |
| 1.9 | 12+ candlestick detectors | Done | exactly 12; `test_candlesticks.py` |
| 1.10 | Signal aggregation engine | Done | `test_aggregator.py` |
| 1.11 | Entry, initial SL and targets | Done | `test_risk.py`, `test_backtest.py` |
| 1.12 | Dynamic trailing stop-loss | Done | 6 methods; property test over 300 random paths |
| 1.13 | Historical backtesting | Done | `test_backtest.py`, `test_walk_forward.py` |
| 1.14 | TEST and LIVE operating modes | Done | Mode system; TEST replay sessions; LIVE pipeline and live paper sessions (`test_paper.py`) |
| 1.15 | 14-session persistent market memory | Done | `test_calendar_data.py`, `test_database.py` |
| 1.16 | Live-market paper-trading engine | Done | `app/paper/`; replay equals the core simulation; restart equivalence |
| 1.17 | Performance analytics | Done | `app/backtesting/metrics.py` (all 22 metrics) |
| 1.18 | Reporting and visualisation | Done | Reports page (metrics, monthly table, pattern statistics, TEST vs paper, CSV/JSON export); equity, drawdown and trade replay charts |
| 1.19 | Automated tests | Done | 313 backend tests (95 % line coverage) including a two-morning LIVE acceptance test, 18 frontend tests, browser end-to-end smoke test |
| 1.20 | Docker deployment | Partial | Backend and frontend Dockerfiles and compose written. Images not built in this sandbox (Docker Hub blocked); container commands and the nginx configuration verified natively. |
| 1.21 | Complete documentation | Done | Backend and dashboard covered in HLD, LLD, API, user, install and developer guides |
| 2.x | NIFTY 50 and BANKNIFTY; intraday and swing; 5m, 15m, 1h, 1d | Done | `Instrument` and `Timeframe` enums; all modules parameterised |
| 2.17 | Persist signals, positions, events and reports | Done | Signals, paper positions, trade events, snapshots, backtest reports |
| 2.IMP | No real-money order path | Done | See section 25 |
| 3 | FastAPI, Uvicorn, Pydantic, SQLAlchemy, Alembic, pandas, NumPy, pytest, WebSockets | Done | `requirements.txt` |
| 3 | SciPy "where mathematically appropriate" | Done (not needed) | Least squares uses `numpy.polyfit`. No SciPy-only algorithm was required. |
| 3 | Redis (optional) | Done (optional) | Compose profile `redis`. Not used for state, as required. |
| 3 | Modular monolith with independent modules | Done | Data, indicators, strategies, patterns, signals, risk, backtesting and API packages |

## 4. Operating modes

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 4.T | TEST: CSV and API history, validation, indicators, strategies, patterns, candlesticks, signals, SL/targets, trailing, backtests, reports, simulated trades only, store results | Done | End-to-end in `test_api.py` |
| 4.T | TEST: replay historical candles | Done | Replay paper sessions; chart replay slider on Market analysis; per-trade replay on Backtesting |
| 4.L | LIVE: Kite feed, candle building, live indicators, strategies and patterns | Done | `LivePipeline` (ticks → candles → storage → sessions); tested with a fake ticker. Not run against live Kite. |
| 4.L | LIVE: risk validation, automatic paper entries, virtual positions, P&L, exits, dashboard updates | Done | Automatic entries through the shared risk engine; Paper trading page updates from `/ws/v1/paper` |
| 4.1 | Central configuration flags (all 15 listed) | Done | `app/config.py`, `.env.example` |
| 4.1 | TEST and LIVE mutually exclusive | Done | Config validator; `test_config_and_safety.py` |
| 4.1 | Never switch modes silently | Done | Boot-time mode difference is audited; `test_database.py` |
| 4.1 | Show mode prominently in the dashboard | Done | Mode band on every page (colour changes in LIVE), with Kite, market, data age and "Real-money orders: off"; `ModeBand.test.tsx` |
| 4.1 | Explicit confirmation to switch | Done | Exact phrase "SWITCH TO LIVE"; `test_api.py` |
| 4.1 | Validate all flags at startup | Done | pydantic settings validation |
| 4.1 | Real-money execution kept disabled | Done | Flag cannot be true; startup fails |
| 4.1 | Audit every mode change | Done | Including refused attempts |
| 4.1 | Store mode and config per backtest and paper session | Done | `backtest_runs` and `paper_sessions` (mode, config, config hash, source backtest) |
| 4.1 | Reject incompatible configurations | Done | 7 incompatibility cases tested |
| 4.1 | Safe shutdown and pause | Done | `POST /system/pause` and `/resume`; worker finishes its job on SIGTERM (verified) |

## 5. Zerodha Kite Connect

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 5.1–3 | Authentication, API key, access-token handling | Done | `authentication.py` (official `login_url`, `generate_session`, expiry hook); redirect callback with one-time state; catch-up and live restart after each login (`test_kite_service.py`, `test_acceptance.py`) |
| 5.4–5 | Instrument-token mapping; NIFTY and BANKNIFTY identification | Done | Exact match on "NIFTY 50" / "NIFTY BANK" in the INDICES segment; tokens loaded at runtime, never hardcoded |
| 5.6 | Historical candles | Done | Chunked to Kite's per-request day caps |
| 5.7 | WebSocket streaming | Done | `market_stream.py` over the SDK's `KiteTicker`, full mode |
| 5.8 | Tick validation | Done | Bad price, wrong instrument, stale or future timestamp |
| 5.9 | Candle aggregation | Done | `candle_builder.py` |
| 5.10 | Reconnection | Done | SDK auto-reconnect; builder marks the bar in progress as partial |
| 5.11 | Connection status | Done | `GET /providers/kite/status` |
| 5.12 | Freshness monitoring | Done | `KiteMarketStream.freshness()` |
| 5.13 | API error handling | Done | Token, input, network and general exceptions mapped |
| 5.14 | Rate limiting | Done | 3 requests/second historical limit; retry with backoff on 429 |
| 5.15 | Session expiry | Done | `TokenException` gives an auth error and the expiry hook marks the session expired |
| 5.16 | Duplicate ticks | Done | De-duplication window |
| 5.17 | Missing-data detection | Done | `DATA_GAP_DETECTED`; gap recovery |
| 5.18 | Data-source metadata | Done | `source` and `volume_semantics` on every candle |
| 5 | Official SDK only; no invented endpoints | Done | `kiteconnect==5.2.2`; only `instruments` and `historical_data` reads |
| 5 | Credentials backend-only; never in responses or logs | Done | Secret redaction tests; response scan test |
| 5 | Abstract provider interface | Done | `base_provider.py` (CSV, database and Kite implementations) |
| 5 | Not tested against the live Kite service | Limitation | No credentials in this environment. Tested with fakes at the SDK boundary. |

## 6. 14-session memory

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 6 | At least 14 completed sessions per instrument and timeframe | Done | `check_readiness`; `test_calendar_data.py` |
| 6 | Trading days, not calendar days | Done | Test: the 14 sessions before 29 Nov 2026 start on 8 Nov |
| 6 | Persist candles, timestamps, source and indicators | Done | `historical_candles` (indicator values computed on demand) |
| 6 | Persist patterns, boundaries, lifecycle, candlesticks, signals, evidence, strategy decisions | Done | `pattern_detections`, `candlestick_detections`, `signals`, `signal_evidence` |
| 6 | Persist initial SL, targets, trailing history, entries, exits, trade events | Done | `paper_trades`, `trade_events`, `backtest_trades` |
| 6 | Session summaries; data-quality events | Done | `trading_sessions.summary`, `data_quality_events` |
| 6 | NIFTY and BANKNIFTY kept separately | Done | Keyed by `instrument_id` |
| 6 | Exclude weekends and exchange holidays | Done | Official NSE 2026 list, including the 15 Jan 2026 closure |
| 6 | Special sessions | Done | Budget day (1 Feb 2026) and Muhurat (8 Nov 2026) |
| 6 | No duplicate candles | Done | Unique constraint and insert-only policy; conflicting revisions logged |
| 6 | Detect and recover missing candles | Done | `SessionMemory.recover`; integration test |
| 6 | Persist across restarts; never delete on restart | Done | Restart test; nothing is ever pruned |
| 6 | 14 is a floor, not the maximum | Done | Test keeps 150+ daily bars |
| 6 | Sufficient indicator warm-up before LIVE | Done | Readiness includes warm-up bars |
| 6 | Show the limitation and block signals when history is insufficient | Done | API refuses with the reason; Overview shows readiness and reasons per series; Paper shows blocked entries |
| 6 | Calendar verified only for 2026 | Limitation | Earlier years are flagged "unverified". 2027 must be added before 1 Jan 2027, or LIVE readiness fails closed. |

## 7. Indicators

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 7.1–19 | EMA 9/21/50/200, SMA 20/50/200, RSI 14, MACD, ATR, ADX, Supertrend, Bollinger, VWAP, Donchian, Keltner, Ichimoku, Pivots, Volume SMA | Done | `REQUIRED` registry (19 entries) |
| 7 | Central registry, configurable periods, reuse | Done | `IndicatorCache` computes once per frame |
| 7 | Correct warm-up; NaN and insufficient-data handling | Done | Seeded smoothing; interior-NaN test |
| 7 | Consistent historical and live calculation | Done | The same functions run on growing frames; prefix test |
| 7 | Tests against known references | Done | Matches TA-Lib; Wilder's worked RSI example |
| 7 | No future leakage | Done | 19 prefix tests; Ichimoku's backward-shifted Chikou is deliberately not produced |
| 7 | Incremental updates; no needless recalculation per tick | Partial | Calculations run only when a candle completes, never per tick. A full O(n) recompute per completed candle was chosen over stateful incremental calculators (fast enough at these sizes). |
| 7 | Document volume semantics | Done | Index volume is stored as unavailable. VWAP and volume indicators return NaN rather than a misleading value. |

## 8. Strategies

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 8 | STR-01 to STR-16 | Done | `app/strategies/*.py` |
| 8 | Common `BaseStrategy`; registry; no single giant function | Done | `base.py`, `registry.py` |
| 8 | Configurable, validated parameters | Done | Invalid-parameter tests |
| 8 | BUY / SELL / HOLD with explanations; standard signal | Done | `TradingSignal` |
| 8 | SL and target inputs for the risk engine | Done | `long_stop`, `short_stop` |
| 8 | NIFTY and BANKNIFTY; applicable timeframes | Done | VWAP and ORB are intraday-only by design |
| 8 | Independently testable; rule re-verification | Done | Every signal is checked against an independent restatement of its rule |
| 8 | Individual backtest results | Done | Per-source breakdown in each run |
| 8 | Individual paper statistics | Done | A paper session can use any single strategy as its signal source; `/reports/test-vs-paper` |
| 8 | Insufficient history and look-ahead | Done | 32 tests (prefix plus garbage-future) |

## 9. Chart patterns

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 9 | PAT-01 to PAT-20 including W, M, flags, reverse flag, H&S, inverse H&S | Done | Hand-drawn shape test for each |
| 9 | Independent of the strategy engine | Done | `app/patterns/` |
| 9 | Stages: swings, geometry, classification, validation, breakout, invalidation, expiry | Done | `PatternScanner` |
| 9 | Pivots only after confirmation | Done | `confirmed_index`; prefix test |
| 9 | Similarity, slope, convergence, duration, ATR tolerance, separation, trend context, volume, breakout, invalidation, expiry checks | Done | `PatternConfig` (40 parameters) |
| 9 | Lifecycle DETECTED → FORMING → COMPLETED → BREAKOUT_CONFIRMED → INVALIDATED / EXPIRED | Done | History stored per pattern |
| 9 | Detection is not a trade signal | Done | Only breakouts vote in aggregation |
| 9 | Full output fields | Done | `DetectedPattern` |
| 9 | Reverse flag without duplicate events | Done | Mirrored detector; one lifecycle per structure |
| 9 | Draw boundaries, necklines and breakouts on the chart | Done | Market analysis draws boundaries (solid), necklines (dashed) and breakout arrows; Patterns page draws one detection with its evidence |

## 10. Candlesticks

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 10 | 12 named patterns | Done | 6 bullish rules plus 6 reflected twins |
| 10 | Thresholds, body and wick ratios, ATR size, context, multi-candle, trend, completed candle | Done | `CandleConfig` |
| 10 | Unit tests | Done | 28 tests |
| 10 | Chart markers | Done | Coloured markers on Market analysis; names and evidence on the Patterns page |

## 11. Signal aggregation

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 11 | Combine strategies, patterns, candlesticks, regime, volume, volatility | Done | `aggregator.py` |
| 11.1–3 | Bullish and bearish confirmations; conflicts | Done | Spec example and conflict tests |
| 11.4 | No duplicate pattern events | Done | Same-bar breakouts collapse into one vote |
| 11.5 | No double-counting of correlated indicators | Done | One vote per strategy family |
| 11.6 | Configurable thresholds | Done | `AggregationConfig` |
| 11.7 | Individual signals preserved, even on conflict | Done | Test |
| 11.8 | Every decision explained | Done | Reasons and conflicts lists |
| 11.9 | Normalised signal | Done | `strategy_id="AGGREGATE"` |
| 11 | Quality score never described as a probability | Done | Disclaimer on every signal and in the API |

## 12. Risk engine

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 12 | One shared engine for strategies, patterns, candlesticks, backtest and paper | Done | Paper calls the same `Simulation.step` |
| 12 | Entry methods: next eligible candle, reference, breakout, pullback, confirmation | Done | Execution assumptions in LLD section 10 |
| 12 | SL methods: ATR, swing, strategy invalidation, Supertrend, buffer; spec formula | Done | Formula test |
| 12 | Reject invalid SL | Done | Wrong side, too small, too large |
| 12 | R-multiple targets T1–T3 | Done | Partial exits |
| 12 | Trailing: ATR, EMA, Supertrend, swing, Chandelier, breakeven | Done | Each method tested |
| 12 | LONG stop never decreases; SHORT never increases | Done | Property test plus engine output check |
| 12 | No future candles in trailing | Done | Updated at bar close, effective from the next bar |
| 12 | Every SL update stored as an event | Done | `SL_UPDATED` with previous, new, method and time |
| 12 | Display SL fields | Done | Signals (initial SL, trailing SL of the linked paper trade, T1–T3, R:R), Paper positions, trade replay with the trailed stop line |

## 13. Backtesting

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 13 | Event-driven chronological replay (all listed steps) | Done | `event_loop.py` |
| 13 | Slippage; costs; brokerage; taxes and charges | Done | Zerodha futures preset (sourced) plus overrides |
| 13 | SL and target gaps; session close; overnight gaps | Done | Exact-P&L gap test |
| 13 | Partial or unavailable data | Done | Orders cancelled across sessions; warnings recorded |
| 13 | Stop and target both crossed in one bar | Done | Stop assumed first, or resolved from lower-timeframe bars when supplied |
| 13 | All 22 metrics plus equity and drawdown curves | Done | Hand-computed metric test |
| 13 | 2021–23 / 2024 / 2025–26 splits; no fabricated data | Done | Coverage check reports gaps and never fills them |
| 13 | Walk-forward; untouched test set; versioning; reproducibility | Done | Test-data tampering leaves the selection unchanged; `POST /backtests/validation` runs splits or rolling folds on the worker; Backtesting page form and results |
| 13 | Not judged successful on one parameter set | Done | Robustness verdict (share positive, neighbour stability) |

## 14. Backtest-to-live workflow

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 14.1–12 | Select, configure, run, review, save and version a configuration | Done | Strategies page (parameters, versions), Backtesting page (configure, run, review, validate); config hashes shown |
| 14.13–16 | Switch to LIVE, verify Kite and memory, load configuration | Done | `from_backtest` loads the tested configuration; live sessions require LIVE mode and Kite; readiness gate per candle |
| 14.17–19 | Live signals and paper trades; compare with backtest | Done | `/reports/test-vs-paper`; Reports page comparison |

## 15. Live paper-trading engine

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 15.all | Virtual portfolio, positions, P&L, snapshots, risk limits, duplicate prevention, pause/resume/stop | Done | `app/paper/`. Duplicate prevention is in the engine (processed-candle tracking, signal keys) and the database (unique entry key); tested with re-sent candles and events. |

## 16. Database

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 16 | All 22 tables | Done | Migration test counts 22 |
| 16 | Primary keys, foreign keys, unique constraints, indexes, timestamps, JSONB, CHECK constraints, transactions | Done | `models.py`; invalid-candle CHECK test |
| 16 | Candle uniqueness `(instrument_id, timeframe, timestamp)` | Done | `uq_candle_identity` |
| 16 | Required indexes | Done | Candle lookup, signal time, pattern time, paper status, trade-event time, backtest status |
| 16 | Alembic migrations | Done | Upgrade, downgrade, upgrade, check |
| 16 | Full event history, not latest state only | Done | Append-only trade events; audit log protected by a database trigger |

## 17. API

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 17 | Market (7), providers (4), strategies (5), patterns (5), signals (4), backtests (6), mode/system (4) | Done | Plus extras: login-url, sync, candlesticks, generate, events, validation, pause/resume, status, audit, whoami (59 operations) |
| 17 | Paper APIs (9) | Done | Plus session detail, events, live status and the TEST-vs-paper report |
| 17 | WebSockets: market, signals, backtests | Done | Envelope with event id, type, instrument, timeframe, timestamp, sequence and payload; resume with `after` |
| 17 | WebSocket: paper | Done | `/ws/v1/paper` |
| 17 | Secrets kept out of responses | Done | Response scan test |

## 18–19. Frontend

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 18 | Eight pages | Done (plus a ninth, Trade log) | Overview, Market analysis, Strategies, Patterns, Signals, Paper trading, Backtesting, Reports; screenshots reviewed at desktop and phone width |
| 19 | Frontend architecture | Done | React Query (server state), Zustand (session, selection), TradingView Lightweight Charts (candles, overlays, panes, markers), Recharts (equity, drawdown, bars); typed API client; resumable WebSocket hook |

## 20–22. Structure, objects and time

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 20 | Backend package layout | Done | All listed modules exist, plus `mode_manager`, `services` and `worker` |
| 20 | `paper/` package | Done | `engine.py`, `virtual_orders.py`, `portfolio.py`, `reconciliation.py`, plus `live.py` and `service.py` |
| 21 | Candle, TradingSignal, DetectedPattern, PaperTrade models and validation | Done | `app/core/models.py` |
| 22 | UTC storage; IST display | Done | Every candle response carries both |
| 22 | Calendar, weekends, holidays, special sessions | Done | Dated session-hour rules (pre-auction, 3 Aug 2026 and 7 Dec 2026) |
| 22 | Missing candles identified; never synthesised | Done | Candle builder, validator and resampler tests |
| 22 | Provider conventions normalised | Done | Daily bars moved to session open; candle timestamp is the bar start (per Kite staff) |
| 22 | Overnight gaps preserved | Done | Test |
| 22 | VWAP never across sessions; ORB reset each session | Done | Tests |
| 22 | Volume availability documented | Done | LLD section 3 |

## 23. Testing

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 23.U | Unit tests (indicators to mode switching, portfolio) | Done | |
| 23.I | Integration tests: ingestion → DB → indicators → strategies → aggregator; patterns → aggregator; backtest → report; Kite adapter → candle builder | Done | `test_api.py`, `test_live_adapters.py`, `test_kite_service.py` |
| 23.I | Integration tests: signal → virtual order → portfolio; candle builder → live pipeline | Done | `test_paper.py`, `test_api.py` |
| 23.I | Integration tests: WebSocket → React | Done | `useStream.test.tsx` (auth message, ordering, resume, backoff, 4401) and `frontend/e2e/smoke.py` (real backend: UI-queued backtest finishes via `/ws/v1/backtests`) |
| 23.S1 | No future candles in decisions | Done | `test_no_lookahead.py`, `test_backtest.py`, pattern and aggregate prefix tests |
| 23.S2 | No duplicate trades for one signal | Done | `test_duplicate_signals_create_one_trade` |
| 23.S3 | No unfavourable SL movement | Done | Property and engine tests |
| 23.S4 | No entry from an incomplete candle | Done | Candle builder, ingestion and next-bar entry tests |
| 23.S5 | No entry with invalid SL | Done | Unit and gap tests |
| 23.S6 | No breakout before candle completion | Done | `test_breakout_requires_a_completed_close_beyond_the_line` |
| 23.S7 | No repeated execution after reconnection | Done | `test_live_pipeline_no_duplicate_entries_after_reconnect` |
| 23.S8 | Correct P&L across overnight gaps | Done | `test_overnight_gap_pnl_is_exact` |
| 23.S9 | No look-ahead from centred pivots | Done | `test_pivots_do_not_exist_before_confirmation` |
| 23.S10 | No test-to-training parameter leakage | Done | `test_no_test_data_leaks_into_selection` |
| 23.S11 | No weekend counted as a session | Done | `test_weekends_and_holidays_are_not_sessions` |
| 23.S12 | No holiday counted as a session | Done | Same test |
| 23.S13 | 14 sessions checked before LIVE signals | Done | `test_readiness_requires_14_complete_sessions` |
| 23.S14 | Insufficient warm-up handled safely | Done | Readiness warm-up and strategy HOLD tests |
| 23.S15 | No real-money order functionality | Done | Static scan plus runtime guard on every SDK write route |
| 23.F | React Testing Library | Done | 16 tests: mode band and switch confirmation, typed-phrase dialog, login without browser storage, stream hook, Signals page, API client, grid parser |

## 24–26. Logging, security, deployment

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 24 | All 23 event types | Done | All defined and emitted |
| 24 | Structured JSON logs with required fields; audit history | Done | `log_event`; append-only audit trigger |
| 25 | Environment secrets; dashboard authentication; roles | Done | Viewer and operator bearer tokens; WebSocket authentication by first message (no tokens in URLs) |
| 25 | Parameterised queries; structured errors; job IDs; safe worker shutdown; persistent state | Done | SQLAlchemy only; `PlatformError` handler; UUID jobs; SIGTERM verified |
| 25 | Database backups | Done | `scripts/backup.sh`, `scripts/restore.sh` |
| 25 | WebSocket reconnection | Done | Sequence resume test |
| 25 | Provider separate from simulation | Done | No import path from providers into backtesting |
| 26 | Backend, worker, PostgreSQL, Redis services | Done | `docker-compose.yml` |
| 26 | Frontend service | Done | `frontend/Dockerfile` (node build → nginx, non-root), `nginx.conf` proxies `/api` and `/ws`, security headers; compose `frontend` service |
| 26 | Persistent volume; uncommitted `.env`; startup, shutdown and backup instructions | Done | `docs/INSTALL.md` |
| 26 | Worker never blocks the API | Done | Separate process; health answered in about 3 ms during a running backtest |

## 27–31. Process deliverables

| Req | Requirement | Status | Evidence / note |
|---|---|---|---|
| 27 | Phases 1–6 | Done | Backend core |
| 27 | Phase 7 | Done | Paper trading and live pipeline |
| 27 | Phase 8 | Done | React dashboard |
| 27 | Phase 9 | Done | `test_acceptance.py` (LIVE mode: Kite callback login, sync, worker backtest, live session, live candles → paper trades → trade log, next-morning re-login restarts the feed, no credential in any response); browser e2e; daily-run guide |
| 30.1–2 | HLD and LLD | Done | `docs/` |
| 30.3 | Architecture diagrams | Done | Mermaid diagrams in HLD |
| 30.19–20 | REST and WebSocket documentation | Done | `docs/API.md`, `docs/WEBSOCKETS.md`, `docs/openapi.json` |
| 30.25–27 | Installation, user and developer guides | Done | Backend and dashboard; `DAILY_RUN.md` for daily operation |
| 30.28 | Final acceptance report | Done | `docs/STATUS.md` (pass 4) |
