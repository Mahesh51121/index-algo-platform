# Indian Index Research & Paper-Trading Platform

Research, backtesting and (from phase 7) live paper trading for **NIFTY 50** and **NIFTY Bank** on 5-minute, 15-minute, 1-hour and daily candles.

> **Simulation only.** This software cannot place real-money orders:
> - there is no code path to do so;
> - the Kite client is locked to read-only market data at runtime;
> - startup fails if order execution is enabled.
>
> Nothing it produces is investment advice, and its quality scores are not probabilities of profit.

## What works today (pass 2: phases 1–7)

- **Market data.**
  - CSV import with strict validation, and Zerodha Kite Connect history and streaming adapters (read-only, official SDK).
  - NSE calendar with 2026 holidays, special sessions and the 2026 closing-auction hour changes.
  - Tick-to-candle building that never invents data.
- **Session memory.** At least 14 completed *trading* sessions per index and timeframe in PostgreSQL, with gap detection, recovery and a fail-closed LIVE readiness check.
- **Analysis.** All of it is proven free of look-ahead by tests:
  - 19 indicators (matching TA-Lib);
  - 16 strategies, each with explanations;
  - 20 mathematical chart-pattern detectors with a full lifecycle;
  - 12 candlestick detectors.
- **Signal aggregation.** Correlated strategies count once, duplicate pattern events collapse, conflicts block entries, and every decision is explained.
- **Risk engine.** Five entry methods, spec-formula stops, R-multiple targets with partial exits, and six trailing methods that never loosen.
- **Backtester.**
  - Event-driven, with conservative fills: gaps fill at the open; stop before target when a candle touches both, unless 5m data shows otherwise.
  - Sourced Zerodha futures charges, 22 metrics, a per-strategy breakdown, and reproducible hashes.
  - Walk-forward and 2021–23 / 2024 / 2025–26 splits with leakage-proof selection and a robustness verdict.
- **Paper trading.** Replay sessions over stored history and live sessions on the Kite feed run the backtest's own simulation one candle at a time. They have pause, resume, stop and reset; they survive restarts; they never enter twice on one signal; and a TEST-vs-paper report compares them with the backtest.
- **Service.**
  - FastAPI with 57 operations and four WebSocket streams.
  - A separate backtest worker.
  - Viewer and operator authentication, an append-only audit log, and Docker Compose.

**309 tests pass, with 95% line coverage.**

## Coming next

- **Phase 8:** React dashboard (eight pages).
- **Phase 9:** full acceptance.

See [`docs/STATUS.md`](docs/STATUS.md) for exactly what is and isn't done, and [`docs/TRACEABILITY.md`](docs/TRACEABILITY.md) for every requirement's status and evidence.

## Quick start

```bash
cp .env.example .env        # set POSTGRES_PASSWORD, API_VIEWER_TOKEN, API_OPERATOR_TOKEN
docker compose up -d --build
open http://localhost:8000/docs
```

Then follow [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md): import CSV history, generate signals, run a backtest.

## Documentation

| Document | Contents |
|---|---|
| [HLD](docs/HLD.md) | Architecture, processes, modes, data and time model, security |
| [LLD](docs/LLD.md) | Every rule, formula and execution assumption |
| [API](docs/API.md) · [WebSockets](docs/WEBSOCKETS.md) · [OpenAPI](docs/openapi.json) | Interface reference |
| [Install & operations](docs/INSTALL.md) | Docker, local install, Kite login, backups, calendar upkeep |
| [User guide](docs/USER_GUIDE.md) | Workflows and how to read the results |
| [Developer guide](docs/DEVELOPER_GUIDE.md) | Layout, ground rules, extending the platform |
| [Traceability](docs/TRACEABILITY.md) · [Status](docs/STATUS.md) | Requirement coverage, test results, limitations |
