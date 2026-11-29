# Developer guide

## Layout

```
backend/
  app/
    config.py               validated settings (the only place flags are read)
    core/                   enums, exceptions, JSON logging + redaction, domain models, mode manager
    data/                   calendar, validator, resampler, candle builder, ingestion, session memory
      providers/            base interface, CSV, stored-history, Kite (read-only), stream adapter
    indicators/             pure indicator functions + registry/cache
    strategies/             BaseStrategy + 16 strategies + registry
    patterns/               pivots, geometry, 20 detectors, lifecycle scanner, candlesticks
    signals/                family voting, conflicts, quality, aggregator
    risk/                   stops, targets, trailing, sizing, pre-trade limits
    backtesting/            costs, fills, event loop, engine, metrics, walk-forward
    database/               SQLAlchemy models (22 tables), repositories, sessions
    api/                    deps (auth), schemas, routes, websocket
    services.py             orchestration shared by API and worker
    main.py / worker.py     process entry points
  migrations/               Alembic
  tests/unit, tests/integration, tests/synthetic.py, tests/pattern_shapes.py
frontend/
  src/app/                  App shell, routes, theme (CSS tokens, light and dark)
  src/services/api.ts       typed fetch client (bearer token, errors, 401 → sign out)
  src/hooks/queries.ts      React Query hooks, one per endpoint
  src/hooks/useStream.ts    authenticated WebSocket with sequence resume and backoff
  src/store/session.ts      Zustand: token (memory only), role, selected index/timeframe
  src/charts/               Lightweight Charts candle chart; Recharts curves
  src/components/           mode band, confirm dialog, panels, loading/empty/error states
  src/pages/                the eight pages and Login
  src/test/                 test setup, fetch mock, render helper
  e2e/smoke.py              browser check against a running stack
  Dockerfile, nginx.conf    production image
```

## Ground rules

1. **No look-ahead.** Anything computed for bar `t` may read bars `≤ t` only.
   - Every new indicator, strategy or detector must pass the prefix tests in `tests/unit/test_no_lookahead.py`: output for bar `t` must not change when later bars are added, or replaced with garbage.
   - Add your component to those tests.
2. **Completed candles only.** Never emit, store or act on a forming candle. Never fill a gap with invented data.
3. **No order path.**
   - Do not call Kite order functions; `test_source_never_calls_order_functions` fails the build if you do.
   - Do not add routes to `_ALLOWED_READS` in `kite_provider.py` unless they are read-only market data.
4. **Secrets.**
   - Read credentials only from `Settings`.
   - Never put them into response models, logs or `public_dict()`.
   - Add new secret fields to the exclusion set in `Settings.public_dict`.
5. **Explain decisions.** Every signal carries human-readable reasons. Quality scores must never be called probabilities.
6. **Time.** Store UTC and convert to IST only for display. Use `ExchangeCalendar` for anything about sessions; never hardcode 09:15–15:30.

## Adding a strategy

1. Create `app/strategies/my_strategy.py`. Subclass `BaseStrategy` and set:
   - `id` (next `STR-NN`), `name`, `family`;
   - `description`, `entry_rules`, `exit_rules`, `stop_logic`;
   - `default_params`.
   - Optionally: `timeframes`, `requires_volume`, `requires_benchmark`.
2. Implement:
   - `warmup_bars()`;
   - `compute(ctx)`, which returns `frame(buy, sell, exit_long, exit_short, long_stop, short_stop, **evidence)` using `ctx.ind.get(...)` for indicators;
   - `explain(row, side)`.
3. Register the class in `strategies/registry.py`.
4. Tests:
   - add a rule restatement in `tests/unit/test_strategies.py::rule`;
   - the parametrised prefix and HOLD tests pick it up automatically.

## Adding a chart pattern

1. Implement `PatternDetector.match(m, view, cfg)`. It returns a `Geometry` (anchors, triggers, invalidation lines, components, evidence, chart lines) or `None`.
   - `view.pivots` holds confirmed pivots only, plus a provisional one when `view.forming`.
   - Read market arrays up to `view.t` only.
2. For a bearish twin, write the bullish geometry and register `Mirrored(MyBullish(), "PAT-NN", "Name")`.
3. Choose `group` and `rank` so the structure supersedes, or is superseded by, overlapping patterns correctly.
4. Add a hand-drawn shape to `tests/pattern_shapes.py`. The parametrised tests then check detection, breakout direction, mirror symmetry and lifecycle order.

## Adding a data provider

Implement `MarketDataProvider`:

- `get_historical(instrument, timeframe, start, end)` returns raw rows (timestamp, open, high, low, close, volume);
- `volume_semantics(instrument)`.

Always route the output through `data.ingestion.ingest`, which validates, stores, updates session memory and records quality events.

## Database changes

```bash
cd backend
# edit app/database/models.py
DATABASE_URL=... alembic revision --autogenerate -m "describe change"
# review the generated file, then
DATABASE_URL=... alembic upgrade head
```

`tests/integration/test_database.py::test_migration_round_trip_and_matches_models` fails if the models and migrations diverge.

## Tests

```bash
export TEST_DATABASE_URL=postgresql+psycopg://…/algo_test   # disposable!
pytest                                   # everything
pytest tests/unit -k patterns            # a subset
pytest --cov=app --cov-report=term
ruff check app tests --select E,F,W,B --ignore E501,B008,B905,E731,E741
```

Frontend:

```bash
cd frontend && npm test && npm run typecheck
```

- Component tests mock `fetch` with `src/test/fetchMock.ts`; pass a function as the handler to return an error status.
- `useStream` takes a `socketFactory` so tests can drive a fake socket.
- New pages should use the `Q` component for loading, empty and error states, and `useAction` for operator actions so errors are shown.

Test data is **synthetic** and labelled as such: seeded random walks in `tests/synthetic.py` and hand-drawn shapes in `tests/pattern_shapes.py`. No test claims to use real market data. Indicator values are checked against TA-Lib, which is a test-only dependency.
