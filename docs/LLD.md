# Low-level design

Module-by-module rules, formulas and execution assumptions. Paths are relative to `backend/app/`.

## 1. Configuration (`config.py`, `core/mode_manager.py`)

`Settings` (pydantic-settings) reads `.env` and the environment and validates the whole set at startup. Startup fails when:

| Condition | Reason |
|---|---|
| `BROKER_ORDER_EXECUTION_ENABLED=true` | No real-order path exists |
| `MINIMUM_TRADING_SESSIONS < 14` | 14 is a floor |
| `APP_MODE=TEST` with `LIVE_MARKET_DATA_ENABLED=true` | Modes are exclusive |
| `APP_MODE=LIVE` without live data, Kite, strategies or risk engine enabled | Incomplete LIVE setup |
| `KITE_DATA_PROVIDER_ENABLED=true` without `KITE_API_KEY` | |
| Paper trading without the risk engine; aggregation without strategies | Dependencies |

Mode switching (`ModeManager.switch`):

1. Check the confirmation phrase exactly.
2. Rebuild `Settings` for the target mode; it must validate.
3. Store `application_settings.mode`.
4. Write a `MODE_CHANGED` audit row.

Refusals are audited too. `public_dict()` is the only form of the configuration that leaves the process. It excludes keys, tokens and connection URLs.

## 2. Exchange calendar (`data/calendar.py`, `data/calendar_data/nse_cm.json`)

- **Holidays:** NSE capital-market circular NSE/CMTR/71775 (same list as FAOP71777), plus the 15 Jan 2026 closure (CMTR72260).
- **Special sessions:** 1 Feb 2026 Budget day, 09:15–15:30 (CMTR72349). 8 Nov 2026 Muhurat, continuous 14:20–15:15 with closing auction to 15:35 (CMTR76941).
- **Session-hour rules** by effective date:

| From | Open | Continuous end | Window end | Basis |
|---|---|---|---|---|
| (earlier) | 09:15 | 15:30 | 15:30 | — |
| 2026-08-03 | 09:15 | 15:15 | 15:35 | Closing Auction Session for derivative-linked stocks; index feeds hold the last continuous value until the auction print |
| 2026-12-07 | 09:15 | 15:30 | 15:40 | Revised CAS (broker bulletin; confirm against the NSE circular) |

- `required_grid(tf)`: bar opens in `[open, continuous_end)`. Missing ones are gaps.
- `optional_grid(tf)`: bars in `[continuous_end, window_end)`. Stored if present; never gaps, never entries.
- `bar_close`: a bar closes at `min(open + tf, continuous_end)`. The last 1h bar of a session is shorter.
- Years in `covered_years` are strict. For other years, `session_for_data` accepts any weekday with data and flags it `verified=False`.
- `last_completed_sessions(now, n)` walks back over sessions whose window has ended. LIVE readiness raises `CalendarCoverageError` for uncovered years (fails closed).

## 3. Candles, validation and volume

**Canonical frame:** UTC `DatetimeIndex` of bar open times; float `open, high, low, close, volume`; volume is NaN when unknown.

**Validator** (`data/validator.py`) rejects a row, giving the reason, for:

- an unparseable timestamp;
- non-numeric, non-positive or non-finite prices;
- `high < max(open, close, low)` or `low > min(open, close)`;
- negative volume;
- a non-trading day;
- a bar outside its session or misaligned to the timeframe grid;
- a duplicate. Identical duplicates keep one copy. Conflicting duplicates are all rejected, because we cannot know which is right.

Naive timestamps are interpreted as IST. Daily bars are normalised to the session open.

**Ingestion** (`data/ingestion.py`), in one transaction:

1. Validate.
2. Drop any candle that has not finished yet (`bar_close > now`).
3. Insert only: `ON CONFLICT DO NOTHING`. A different value for a stored candle becomes a `conflicting_revision` quality event; the stored value wins.
4. Update `trading_sessions` for completed sessions.
5. Write quality events and market events (`DATA_RECEIVED`, `CANDLE_VALIDATED`, `CANDLE_REJECTED`, `DATA_GAP_DETECTED`, `SESSION_MEMORY_UPDATED`).

**Volume semantics.** Kite returns `volume: 0` for indices because they are not traded; this is stored as NULL with `volume_semantics="none_index"`.

- VWAP and Volume SMA return NaN without volume.
- STR-06 (VWAP Reclaim) and STR-12 (Volume Breakout) report "no volume data" and HOLD.
- Pattern breakouts record `volume: unavailable`.
- A CSV may supply a proxy volume (for example index futures). It is used as given, and its semantics are recorded as `unknown`.

## 4. Candle builder (`data/candle_builder.py`)

One builder per instrument and timeframe. It consumes ticks with exchange timestamps.

- **Invalid** (counted, ignored): wrong instrument, naive time, non-positive price, more than 10 s in the future, outside a session.
- **Duplicate:** same `(time, price, cumulative volume)` within a 20,000-tick window.
- **Late:** a tick for a bucket already emitted is ignored. Completed candles are immutable.
- **Completion:** a bar is emitted when a tick for a later bucket arrives, or by `flush(now)` once `now ≥ bar_close + 2 s`.
- **Partial** (`is_complete=False`; downstream never signals on it), when:
  - collection started more than 60 s after the bar opened;
  - a tick gap was over 60 s;
  - ticks stopped before the bar's close;
  - the connection dropped during the bar.
- **Missing buckets** between emitted bars are logged as `DATA_GAP_DETECTED`, never filled.
- **Volume** is the difference in cumulative volume inside the observed ticks, or None for indices.

`KiteMarketStream` subscribes in full mode, because full mode carries the exchange timestamp. The SDK builds naive datetimes in the host's local zone; the adapter converts them with `astimezone()`. Freshness counts as stale after 30 s without a tick.

## 5. Indicators (`indicators/`)

| Name | Definition | Warm-up bars |
|---|---|---|
| EMA n | α = 2/(n+1), seeded with the SMA of the first n values (TA-Lib convention) | 3n |
| SMA n | Rolling mean | n |
| RSI 14 | Wilder smoothing of gains and losses; 50 when flat | 70 |
| MACD 12/26/9 | EMA12 − EMA26; signal = EMA9 of MACD | 87 |
| ATR 14 | Wilder average of true range | 70 |
| ADX 14 | Wilder DI± and DX → ADX | 112 |
| Supertrend 10, 3 | HL2 ± 3·ATR10 with standard band ratchet | 80 |
| Bollinger 20, 2 | SMA20 ± 2·population SD | 21 |
| VWAP | Σ(typical × volume)/Σvolume, **reset each IST session**; NaN after any unknown volume in the session; NaN on daily bars | 1 |
| Donchian 20 | Rolling max high / min low | 21 |
| Keltner 20/10/2 | EMA20 ± 2·ATR10 | 60 |
| Ichimoku 9/26/52/26 | Tenkan, Kijun, spans shifted forward 26 (the cloud at bar t was computed at t−26). The backward-shifted Chikou line is **not** produced because it uses the future; strategies use `close[t] vs close[t−26]` instead. | 78 |
| Pivot points | Classic floor pivots from the **previous** day (or week/month) | 1 session |
| Volume SMA 20 | Rolling mean, NaN when there is no volume | 20 |

Reference tests: EMA, SMA, RSI, ATR, Bollinger and Donchian match TA-Lib to 1e-7; ADX and MACD match after 400 bars (seed-decay convention); RSI matches Wilder's worked example.

## 6. Strategies (`strategies/`)

All strategies return per-bar `buy, sell, exit_long, exit_short, long_stop, short_stop` plus evidence columns. `run()` blanks signals during warm-up and when the strategy is unavailable (wrong timeframe, no volume, no benchmark, short history).

| ID | Entry rule (BUY; SELL mirrors it) | Exit | Invalidation stop |
|---|---|---|---|
| STR-01 EMA Crossover | EMA9 crosses above EMA21 and close > EMA50 | Opposite cross | 10-bar low |
| STR-02 Supertrend | Direction flips −1 → +1 | Opposite flip | Supertrend line |
| STR-03 RSI Reversal | RSI crosses up through 30 and close > previous close | RSI ≥ 55 | 10-bar low |
| STR-04 Bollinger Breakout | Close crosses above the upper band while bandwidth rises | Close < middle | Middle band |
| STR-05 Donchian Breakout | First close above the prior 20-bar high | Close < prior 10-bar low | Prior channel middle |
| STR-06 VWAP Reclaim | Close > VWAP after ≥ 3 closes below it in the same session (needs volume) | Close < VWAP | Excursion low |
| STR-07 Opening Range Breakout | First close above the first 15 minutes' high, before 240 minutes; once per direction per session; skipped if the opening bars are incomplete | Close < range middle | Range middle (or opposite side) |
| STR-08 MACD Momentum | MACD crosses above signal, histogram rising, close > EMA50 | Opposite cross | 10-bar low |
| STR-09 ADX Pullback | ADX > 25, +DI > −DI, a low touched EMA21 within 5 bars, close > previous high and > EMA | ADX < 20 or DI reversal | Pullback low |
| STR-10 RSI Divergence | Lower pivot low with RSI higher by ≥ 3 (first RSI ≤ 45); fires on the **confirmation** bar of the second pivot | RSI ≥ 55 | Second pivot |
| STR-11 Pivot Breakout | Close crosses above R1 (previous day; daily bars use the previous week) | Close < pivot | Pivot |
| STR-12 Volume Breakout | Close above the prior 20-bar high with volume ≥ 1.5× the prior average (needs volume) | Close < range middle | Broken level |
| STR-13 Ichimoku | Tenkan crosses above Kijun, close above both spans and above close[t−26] | Close < Kijun | Kijun or cloud edge |
| STR-14 Keltner Breakout | Close crosses above the upper Keltner band | Close < middle | Middle EMA |
| STR-15 Statistical Mean Reversion | 20-bar z-score crosses up through −2 while ADX < 25 | z ≥ 0 | Close − 2·ATR |
| STR-16 Relative Strength | 20-bar momentum of price/benchmark crosses +0.5 % and close > EMA50; exact-timestamp alignment only | Momentum < 0 | 10-bar low |

Families for aggregation: trend (01, 02, 08, 09, 13), breakout (04, 05, 07, 11, 12, 14), mean_reversion (03, 10, 15), vwap (06), relative_strength (16).

## 7. Chart patterns (`patterns/`)

**Pivots.** A swing high at `p` must be strictly above the previous L highs and at least equal to the next R highs; ties resolve to the earliest bar. It exists only from `p+R`. The `ZigZag` keeps an alternating H/L sequence built in confirmation order. A provisional pivot (the running extreme, not yet confirmable) drives the FORMING stage.

**Bearish twins** run the bullish geometry on a price-negated market (open/close negated, high and low swapped). Mirrored pairs are therefore symmetric by construction; tests confirm identical lifecycles on reflected data.

**Shared tolerances** (`PatternConfig`): price similarity is `|a−b| ≤ min(0.75·ATR, 1.5 % of price)`; minimum height 2·ATR; breakout = completed close beyond the trigger line ± 0.1·ATR; invalidation buffer 0.25·ATR; expiry 30 bars. The percentage term is the only level-dependent rule.

| Pattern | Geometry |
|---|---|
| PAT-01/02 Double bottom/top | L–H–L with similar lows, separation 5–120 bars, prior move from above the neckline, height ≥ 2·ATR; neckline = intervening high |
| PAT-03/04 H&S / inverse | Five pivots; head beyond both shoulders by ≥ 0.75·ATR; shoulders within 1.25·ATR; neckline through the two troughs with slope ≤ 0.2·ATR per bar; time symmetry between 1/3 and 3 |
| PAT-05/06 Triple top/bottom | Three similar extremes (pairwise); a clearly deeper middle is rejected as H&S; neckline = extreme intervening level |
| PAT-07/08 Bull / bear (reverse) flag | Pole ≥ 4·ATR in ≤ 12 bars with path efficiency ≥ 0.6; 5–25 bar consolidation retracing ≤ 50 %; envelope lines parallel and flat or counter-trend |
| PAT-09/10 Pennants | Same pole; consolidation with upper slope < −0.04·ATR and lower > +0.04·ATR |
| PAT-11/12/13 Triangles | Lines fitted through the last 4–5 pivots (fit error ≤ 0.6·ATR), converging (end width ≤ 0.75 × start); flat upper / rising lower = ascending; mirror = descending; both converging = symmetrical (both triggers) |
| PAT-14/15 Rising/falling wedge | Both lines sloping the same way and converging; rising breaks down, falling breaks up |
| PAT-16/17 Cup and handle / inverse | Rims within 1.5·ATR, 20–120 bars apart, depth ≥ 3·ATR, quadratic fit R² ≥ 0.75 with vertex in the middle half and ≥ 40 % of closes in the bottom third (rejects V shapes); handle retraces 10–50 % |
| PAT-18 Rectangle | Both lines flat and roughly parallel |
| PAT-19 Diamond | Six pivots: broadening then contracting by ≥ 0.5·ATR steps; direction from the prior trend |
| PAT-20 Rounding bottom | From a swing-high rim, a U-shaped base of 25–100 bars (R² ≥ 0.8, bottom in the middle 40 %) recovering ≥ 75 % of its depth |

**Lifecycle engine** (`PatternScanner`):

- Each bar first evaluates active candidates, then asks detectors for new or updated geometry.
- Pivot patterns may confirm a breakout on the bar that completes them. Bar-fitted patterns (flags, pennants, cups, rounding) wait for the next completed bar, because their lines used bar t.
- After a breakout, a close back beyond the opposite level means INVALIDATED ("failed breakout"); otherwise the pattern EXPIRES after 30 bars.

**De-duplication.** A structure is identified by its anchor pivots and gets one lifecycle. Within a group, higher-rank structures supersede their parts: triple and H&S over double; diamond over H&S; cup over rounding. A newly completed structure also replaces a still-FORMING candidate of another type on the same anchors, for example a flag that turns out to be a pennant.

**Quality score** (0–100): weighted symmetry, fit, trend context, volume (only when measurable) and breakout strength. Not a probability.

## 8. Candlesticks (`patterns/candlesticks.py`)

Six bullish rules; the bearish twins run on reflected candles. "Prior downtrend" means the close fell ≥ 1·ATR over the 10 bars **before** the pattern's first candle (configurable; can be turned off).

| Pattern | Rule (defaults) |
|---|---|
| Bullish / bearish engulfing | Previous candle opposite colour; current opens ≤ previous close (±0.02·ATR) and closes beyond the previous open; larger body |
| Hammer / shooting star | Range ≥ 0.3·ATR; body ≤ 35 % of range; lower wick ≥ 2× body; upper wick ≤ 15 % of range |
| Morning / evening star | Long first body (≥ 0.6·ATR); small star (≤ 50 % of first body) at or below the first close; third closes past the first body's midpoint |
| Piercing line / dark cloud cover | Long first body; second opens at or below the first close and closes ≥ 50 % into the first body but not beyond its open |
| Three white soldiers / black crows | Three long bodies, each opening inside the previous body and closing higher, upper wicks ≤ 30 % |
| Dragonfly / gravestone doji | Body ≤ 10 % of range; long wick ≥ 65 %; other wick ≤ 10 % |

## 9. Aggregation (`signals/`)

1. For each source, take the most recent non-zero signal in the last `window` (3) bars.
2. **Family vote:** +1, −1, or mixed if members disagree. A bar on which one source itself was mixed (for example opposite candlesticks) stays mixed for the window. A family counts once, with weight from `family_weights` (chart pattern 1.5, candlestick 0.5, others 1).
3. **Trigger:** a strategy or pattern breakout must fire *on this bar* in the leading direction (configurable). This stops one setup re-signalling for `window` bars.
4. **Bullish** when ≥ `min_confirmations` (2) families agree, the weight margin is ≥ 1, there is a trigger, and no conflict.
5. **Conflict** when opposing weight + ½ × mixed weight ≥ 0.5 × leading weight. The output is "CONFLICT — NO NEW SIMULATED ENTRY"; individual signals are kept.
6. **Filters** (decision becomes FILTERED):
   - ATR percentile above 0.98 (rolling 250 bars);
   - counter-regime, when `regime_filter=block` (regime from close vs EMA200 and EMA50 vs EMA200);
   - volume, when required.
7. **Quality** = weighted agreement (0.35), breadth (0.25), regime alignment (0.15), pattern quality (0.15), volume (0.10). Unmeasurable parts are dropped from the denominator.

The stop carried by the aggregate is the tightest valid invalidation among voting strategies, plus the pattern invalidation.

## 10. Risk and execution (`risk/`, `backtesting/`)

**Initial stop.**

- LONG combined (spec formula): `max(swing_low − buffer, entry − k·ATR)`. SHORT mirrors it.
- Other methods: `atr`, `swing`, `strategy`, `supertrend`.
- Rejected when: on the wrong side; risk < 0.25·ATR; risk > 6·ATR; risk > 5 % of price.
- The stop is computed from signal-bar values against the **actual fill**. A gap through the planned stop cancels the entry.

**Targets.** `R = |entry − SL|`; `Tk = entry ± R·rr_k`, default rr = 1, 2, 3 with exits of 50 / 25 / 25 %.

**Trailing** runs at each bar close using data up to that bar and applies from the next bar.

- Candidates: breakeven (after 1R, optional offset), ATR (close − 2.5·ATR), Chandelier (best price since entry − 3·ATR), EMA21, Supertrend (same direction only), swing (5-bar extreme).
- The tightest valid candidate wins.
- Candidates at or beyond the current close are ignored.
- The stop is only ever replaced by a tighter one. Each change is an `SL_UPDATED` event with previous, new, method and time.

**Sizing.** `units = equity × risk_per_trade / R`, capped at `max_leverage × equity / price`, rounded down to `lot_size` (set it from current exchange specifications; the default is 1 index unit).

**Pre-trade limits.** Long/short allowed, max open positions, max trades per day, daily loss limit, and the intraday cut-off (30 minutes before the continuous session ends).

### Entry methods (execution assumptions)

| Method | Order | Fill |
|---|---|---|
| `next_open` (default) | Market at the next bar | Next bar's open + adverse slippage |
| `reference` | Limit at the signal close (± offset·ATR), valid `valid_bars` | Fills if the bar trades through the limit; at the open if it gaps past it; no improvement beyond the limit |
| `breakout` | Stop-entry at the signal bar's high + 0.05·ATR (low − for SHORT) | Gap beyond the level: open + slippage; otherwise the level + slippage |
| `pullback` | Limit at close − 0.5·ATR | Like `reference` |
| `confirmation` | Waits for the next bar to close in the signal direction, then market at the following open | As `next_open`, one bar later; cancelled if not confirmed |

An intrabar fill checks only the stop on that bar; targets are never credited on it, because the price order after the fill is unknown.

### Exits on each bar (conservative order)

1. **Open beyond the stop:** exit everything at the open (`stop_gap`).
2. **Open beyond a target:** credited at the target price only, with no price improvement.
3. **Stop and target both inside the bar:**
   - With lower-timeframe bars, replay them in order. Each target is credited only if it was reached before the stop. A sub-bar touching both counts as stop.
   - Without them, the stop is assumed (`stop_ambiguous_bar`).
4. **Otherwise:** the stop, or targets with partial exits.
5. **At the close:**
   - intraday square-off on the bar that closes at the continuous-session end (`session_close`), or on a session's last available bar if its data ends early (`session_close_data_ended_early`). Closing-auction window bars are excluded from simulation, so they never fill entries, stops or targets;
   - a strategy exit or opposite signal exits at the next open (`opposite_signal=exit` does not open the reverse trade; `reverse` does);
   - the trailing update.

**Overnight positions** (1h/1d by default) carry gaps; the gap exit above makes the P&L exact.

**Duplicate protection.** Each signal key `source:bar:direction` is handled at most once. A same-direction signal while a position or order is open is rejected and logged.

### Costs (`backtesting/costs.py`)

The index is modelled as traded through an index future at the index price (basis ignored). Preset `zerodha_futures_2026`, read from zerodha.com/charges on 29 Nov 2026:

| Charge | Rate |
|---|---|
| Brokerage | min(₹20, 0.03 %) per order |
| STT | 0.05 % on sells |
| NSE transaction | 0.00183 % |
| SEBI | ₹10 per crore |
| Stamp duty | 0.002 % on buys |
| GST | 18 % on brokerage + transaction + SEBI |
| Slippage | 1 bp per market fill |

Every value can be overridden; preset `zero` disables costs.

### Metrics (`backtesting/metrics.py`)

| Metric | Definition |
|---|---|
| Win rate | wins / trades |
| Profit factor | gross profit / \|gross loss\| (None without losses) |
| Expectancy | Mean net P&L per trade |
| Average R | Mean of net P&L / (initial risk × quantity) |
| Drawdown | Bar-close equity minus running peak (absolute and %) |
| Sharpe, Sortino | Daily equity returns (IST dates), annualised √252; Sortino uses downside deviation |
| Monthly / yearly | Grouped by IST exit date |
| Curves | Thinned to 2,000 points, keeping the worst drawdown point |

Reproducibility: `config_hash` = SHA-256 of the canonical configuration JSON; `data_hash` = SHA-256 of the candles; `result_hash` = SHA-256 of trades and metrics. The same configuration and data give the same `result_hash` (tested).

### Walk-forward (`backtesting/walk_forward.py`)

- **Coverage:** sessions with data compared with expected sessions (exact in verified years; a weekday upper bound otherwise). Incomplete splits are reported as unavailable; nothing is filled.
- **Selection:** a grid on training, choice on validation. The test split is removed from the frame **before** selection runs.
- **Robustness:**
  - share of eligible parameter sets with a positive score;
  - median score;
  - the median of neighbours one grid step from the best;
  - the train–validation gap.
  - The verdict is `robust` or `fragile`.
- **Test evaluation:** the frozen parameters, hashed, are evaluated once. Every evaluation window may use earlier bars for warm-up; only trades **entered** in the window count.
- **Rolling walk-forward:** choose on `[k, k+train)`, evaluate on the next `test_months`.
- **As a job:** `POST /backtests/validation` stores `{...base config, "validation": spec}` in `backtest_runs.config`. The worker sees the `validation` key, loads every stored candle for the index and timeframe (the splits or folds define the periods), runs `run_validation`, and stores the report as the `validation` metrics scope with data and result hashes. Strategies in the grid are added to the base strategy list so the grid always affects the signal.

## 11. Persistence

The 22 tables are in `database/models.py` and created by migration `0001`. Key constraints:

- `historical_candles`: unique `(instrument_id, timeframe, timestamp)`; CHECK for OHLC consistency and volume ≥ 0.
- `pattern_detections`: unique `(instrument_id, timeframe, pattern_key)`; lifecycle, lines and evidence are JSONB and updated in place as the pattern progresses.
- `signals`: unique `dedupe_key` (`instrument:timeframe:source:time`); `signal_evidence` rows per voting source.
- `trade_events`: append-only; CHECK that exactly one of paper trade or backtest run is the parent.
- `paper_trades`: unique `(paper_session_id, entry_key)`, which prevents duplicate paper entries at the database level.
- `audit_logs`: a trigger rejects UPDATE, DELETE and TRUNCATE.
- Deleting a backtest cascades to its trades, events and metrics; audit rows are untouched.

## 12. API security and envelopes

- **REST:** `Authorization: Bearer <token>`. The viewer token allows GET; the operator token is also required for POST, PATCH and DELETE. `GET /system/health` is open and reveals nothing.
- **WebSocket:**
  - The first client message must be `{"type": "auth", "token": …}` within 5 s, or the socket closes with code 4401.
  - Each message has the envelope `{event_id, event_type, instrument, timeframe, timestamp, sequence, payload}`.
  - `sequence` is the source row id, so it is monotonic. Clients resume with `?after=<last sequence>`; a gap in sequence numbers means missed messages.

## 13. Paper trading (`paper/`)

**One simulation, two drivers.** The backtest `Simulation` exposes `step(i, entries_blocked)`. The paper engine calls it once per new completed candle, so paper trades follow exactly the backtest's fill, stop, target, trailing, cost and limit rules.

- **Replay sessions (TEST mode)** advance through stored history on the worker, 500 candles per step. Pause and stop take effect between steps.
- **Live sessions (LIVE mode)** advance each time the live pipeline stores a completed candle.

**Frame and state.**

- The engine indexes a frame starting at the session's `origin`. That is about 600 bars, or at least 20 sessions, before the start, enough for 14 sessions and warm-up.
- After every batch it saves `simulation_state()` as JSON in `paper_sessions.state`: cash, positions with trailing state and target hits, pending orders, signal keys seen, daily statistics, and sequence counters.
- A new engine restores it with `restore_simulation()`. Bar indices are re-derived from saved timestamps, so candles later recovered into the past cannot shift positions.
- Tested: a replay restarted every 137 candles equals one uninterrupted run, and a replay equals the core simulation trade for trade.

**Growing frames.** With `growing=True`:

- the newest candle is never treated as the end of a session; square-off happens on the bar that closes at the continuous-session end;
- a signal on the newest candle waits for the next candle;
- if a session's closing candle never arrived, intraday positions are closed at the next session's open (`missed_session_close`).

**Entry gate.** Entries are blocked (open positions are still managed) when:

- the session is paused;
- the system is paused;
- the candle's readiness check fails. Live sessions use the strict calendar check (14 completed sessions plus warm-up). Replays use the data-based check, so years without a verified calendar still work.
- Only completed sessions count, so the answer does not depend on when the engine started.

Blocked signals are logged as `SIGNAL_REJECTED` with the reason.

**Persistence** (`virtual_orders.py`):

| Simulation event | Database effect |
|---|---|
| `SIMULATED_ENTRY` | Inserts `paper_trades`. The unique `(session, entry_key)` constraint refuses a second entry for the same signal (replays, reconnects, restarts). |
| `SL_UPDATED` | Updates `current_sl` |
| Partial `SIMULATED_EXIT` | Adds to `realized_pnl` |
| Final `SIMULATED_EXIT` | Status CLOSED, exit price, net P&L |

- Every event is also a `trade_events` row.
- Signals generated or rejected go to `market_data_events`.
- Portfolio snapshots are taken every candle (live) or at each session end (replay).
- `realized_pnl` includes every cost paid so far, so Σ`realized_pnl` = engine cash − starting capital. Reconciliation checks this, open positions and stops, and duplicate entries.

**Portfolio.**

- Unrealised P&L = Σ direction × (last close − entry) × remaining.
- Blocked margin = Σ entry × remaining ÷ max leverage.
- Available balance = equity − blocked margin.

**Live pipeline** (`live.py`):

- It runs inside the API process, which holds the Kite session in memory, so the access token is never shared between processes.
- Tick callbacks only build candles. Completed candles go through a queue to a processing thread, which stores them (insert-only) and advances matching live sessions.
- A flush thread completes candles by the clock when no tick arrives.
- Partial candles are never stored or traded. A data-quality event is recorded, and history sync recovers the bar later.

## 14. Dashboard (`frontend/`)

- **Data flow.** Each page reads through React Query hooks (`hooks/queries.ts`). Operator actions go through `useAction`, which shows the server's error text and invalidates the affected queries.
- **Streams.** `useStream(path, {onMessage})` opens the socket, sends `{"type":"auth","token"}` first, drops messages whose `sequence` is not above the last one seen, reconnects with `?after=<last>` after 1, 2, 4 … 30 s, and stops on close code 4401. Pages use it to invalidate queries (backtest progress, paper events, new signals).
- **Charts.** `CandleChart` converts UTC times to IST-shifted chart time, so axis labels read in IST. Overlays are line series on the price pane; RSI, MACD and ATR get their own panes. Pattern `lines` from the API are drawn as two-point line series (solid boundaries, dashed necklines), and breakouts as arrow markers. The replay slider hides candles after the chosen one; it does not recompute anything, because every stored detection already has the time it became known.
- **What is drawn.** Only confirmed breakouts are drawn on Market analysis, because a detected pattern alone is not evidence. All detections, with lifecycle, are on the Patterns page.
- **Confirmations.** Mode switch (`SWITCH TO LIVE`/`SWITCH TO TEST`), paper reset (`RESET PAPER`) and resume (`RESUME`) use `ConfirmDialog`, which enables its button only on the exact phrase; the backend checks the phrase again.
- **Production serving.** nginx serves `dist/`, falls back to `index.html` for client routes, caches hashed assets for a year, proxies `/api` and `/ws` (with upgrade headers and a one-hour read timeout), and sends `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` and a Content-Security-Policy on every response.

## 15. Daily Kite login and catch-up (`services.KiteService`, `main.after_kite_connect`)

- **Login state.** `begin_login()` adds `redirect_params=state%3D<random>` to the Kite login URL and keeps the state in memory for 10 minutes. Kite returns `redirect_params` to the redirect URL with the `request_token`. The unauthenticated callback exchanges the token only if `consume_state` finds a live, unused state; otherwise it shows the token so an operator who did start the login can paste it on Overview.
- **Catch-up.** After a successful login, a background thread syncs the last 10 days for every (index, timeframe) that has Kite-sourced candles or a running or paused live paper session. Each series is independent; failures are recorded per series in `last_catch_up`. Gap recovery runs as part of each sync.
- **Live restart.** If the stored mode is LIVE and a live paper session is running or paused, the pipeline is stopped and replaced, so the new stream uses the new access token. Candle builders start fresh; a bar in progress at the restart is partial and is never stored or traded, and history sync recovers it later.
- **Access token.** Held in the backend process memory only. A backend restart needs a new Kite login.
