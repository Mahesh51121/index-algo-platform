# User guide

This guide covers what you can do in this release (backend phases 1–7) through the API. The dashboard pages arrive in Phase 8 and will call the same endpoints.

> This is a research and simulation tool. It never places real orders, and nothing it shows is investment advice. A quality score measures how well a setup matches the configured rules; it is not a probability of profit.

Examples assume:

```bash
API=http://localhost:8000/api/v1
OP="Authorization: Bearer $API_OPERATOR_TOKEN"
VIEW="Authorization: Bearer $API_VIEWER_TOKEN"
```

## 1. Load history

**From CSV.** One file per instrument and timeframe. Columns: `timestamp,open,high,low,close[,volume]`. Times are IST bar **open** times.

```bash
curl -H "$OP" -F file=@NIFTY_15m.csv -F instrument=NIFTY -F timeframe=15m $API/market/import
```

The response lists accepted rows and rejections by reason. Rejections include weekend or holiday rows, rows outside session hours, inconsistent OHLC values and conflicting duplicates.

- Candles already stored are never overwritten. A different value arriving later is logged as a data-quality event.
- Load **both** NIFTY and BANKNIFTY: STR-16 (Relative Strength) compares one against the other.

**From Kite.** See `INSTALL.md` → "Connecting Zerodha Kite".

**Check what you have:**

```bash
curl -H "$VIEW" "$API/market/status"
curl -H "$VIEW" "$API/market/sessions?instrument=NIFTY&timeframe=15m"
```

`live_ready` needs the last 14 *trading* sessions complete. Weekends, exchange holidays and the Muhurat or Budget-day sessions are handled by the exchange calendar.

## 2. About index volume

NIFTY and BANKNIFTY are indices, not traded instruments, so they have no traded volume of their own. Kite reports 0, which the platform stores as *unavailable*. As a result:

- VWAP Reclaim (STR-06) and Volume Breakout (STR-12) stay on HOLD and say why;
- pattern breakouts show "volume: unavailable";
- the aggregator never uses volume as confirmation.

If you have a volume proxy (for example the near-month index future), you can put it in the CSV `volume` column. It is then used as given.

## 3. Configure strategies

```bash
curl -H "$VIEW" $API/strategies                       # rules, parameters, warm-up
curl -X PATCH -H "$OP" -H 'Content-Type: application/json' \
     -d '{"instrument":"NIFTY","timeframe":"15m","enabled":true,"params":{"fast":5,"slow":21}}' \
     $API/strategies/STR-01/config
```

- Each distinct parameter set gets a version number and a hash, so results stay reproducible.
- Disable a strategy with `"enabled": false`.
- Invalid parameters are rejected with the reason, for example a fast period longer than the slow one.

## 4. Detect patterns and generate research signals

```bash
curl -H "$OP" -H 'Content-Type: application/json' \
     -d '{"instrument":"NIFTY","timeframe":"15m","persist_last":50}' $API/signals/generate
curl -H "$VIEW" "$API/signals?instrument=NIFTY&source=AGGREGATE&actionable_only=true"
curl -H "$VIEW" "$API/signals/123"                     # reasons, conflicts, per-source evidence
curl -H "$VIEW" "$API/patterns/detected?instrument=NIFTY&timeframe=15m"
```

### How an aggregate decision is made

- **Family votes.** Each source votes within a short window (default 3 candles). Sources in the same family count once: five trend-following strategies agreeing is one vote, not five.
- **Bullish or bearish research signal.** At least 2 families must agree, and one strategy or pattern breakout must fire on *this* candle.
- **Conflict — no new simulated entry.** Meaningful evidence points both ways. The individual signals are still listed.
- **Filtered.** Volatility is extreme, or (if configured) the signal is against the trend regime.

### Pattern lifecycle

DETECTED → FORMING (the last swing is not confirmed yet) → COMPLETED → BREAKOUT_CONFIRMED (a completed close beyond the line) → INVALIDATED or EXPIRED.

Only a confirmed breakout counts as evidence.

## 5. Run a backtest

```bash
curl -H "$OP" -H 'Content-Type: application/json' -d '{
  "instrument":"NIFTY","timeframe":"15m","start":"2025-01-01","end":"2025-12-31",
  "risk":{"stop":{"method":"combined","atr_multiple":2},"targets":{"rr":[1,2,3]}},
  "costs":{"preset":"zerodha_futures_2026","slippage_bps":1}}' $API/backtests
curl -H "$VIEW" $API/backtests/<job_id>            # status, metrics, per-strategy breakdown
curl -H "$VIEW" $API/backtests/<job_id>/trades
curl -H "$VIEW" "$API/backtests/<job_id>/events?trade_ref=T00001"   # replay one trade
```

### Reading the results

- **Per-source breakdown.** `breakdown` runs every strategy, all patterns and all candlesticks as *independent* signal sources through the same risk and cost model.
- **Look at more than one number.** Check the trade count, drawdown and the monthly table, not only net P&L. A small number of trades proves little.
- **Conservative fills.**
  - When a candle touches both stop and target, the stop is assumed to have come first.
  - To resolve that from finer data, load 5m candles and set `"intrabar_timeframe":"5m"`.
  - Gaps fill at the open.
  - Intraday positions are closed at the session end.
- **Costs.** Modelled as if trading the index future at the index price. Verify the rates against your broker.

## 6. Validate before trusting a configuration

Use the chronological splits in `backend/app/backtesting/walk_forward.py`. The API endpoint for these arrives with the dashboard. The splits are:

- train 2021–2023;
- validate 2024;
- test 2025–2026, untouched until the end.

What it does:

- Each split is checked for data coverage first. Missing years are reported, never filled.
- Parameters are chosen without ever seeing the test period.
- The result says **robust** or **fragile**. "Fragile" means the best result depends on one parameter combination, or nearby settings don't hold up; treat it as a warning.

## 7. Modes, pause and audit

```bash
curl -H "$VIEW" $API/system/mode
curl -H "$OP" -H 'Content-Type: application/json' \
     -d '{"mode":"LIVE","confirmation":"SWITCH TO LIVE"}' $API/system/mode
curl -X POST -H "$OP" $API/system/pause
curl -H "$VIEW" $API/system/audit
```

- **LIVE** means live market data with simulated (paper) trades. It can be selected only when the Kite configuration is complete.
- **Every switch is audited,** including refused attempts.
- **The audit history cannot be edited or deleted,** even through the database.

## 8. Paper trading

### Replay a tested configuration over history (TEST mode)

```bash
curl -H "$OP" -H 'Content-Type: application/json' -d '{
  "name":"Oct-Nov replay","kind":"replay","from_backtest":"<job_id>",
  "replay_start":"2026-10-01T00:00:00+05:30","replay_end":"2026-11-27T23:00:00+05:30"}' \
  $API/paper/sessions
```

The worker replays the stored candles one at a time, using the same rules as the backtest. Follow along with:

```bash
curl -H "$VIEW" $API/paper/sessions/<id>          # status, portfolio, reconciliation
curl -H "$VIEW" "$API/paper/positions?session_id=<id>"
curl -H "$VIEW" "$API/paper/trades?session_id=<id>"
curl -H "$VIEW" "$API/paper/sessions/<id>/events"
curl -H "$VIEW" "$API/reports/test-vs-paper?session_id=<id>"
```

### Live paper trading (LIVE mode)

1. Connect Kite and sync at least 30 days of history for the index and timeframe (see `INSTALL.md`).
2. Switch the mode: `{"mode":"LIVE","confirmation":"SWITCH TO LIVE"}`.
3. Start the session:

   ```bash
   curl -H "$OP" -H 'Content-Type: application/json' \
        -d '{"name":"live NIFTY 15m","kind":"live","from_backtest":"<job_id>"}' $API/paper/sessions
   ```

The backend then streams Kite ticks and builds candles. On every completed candle it runs the analysis and, when the configured conditions are met, opens, manages and closes **simulated** positions. Watch `/ws/v1/paper` or poll the endpoints above.

### Controls

| Action | Request | Effect |
|---|---|---|
| Pause | `POST /paper/sessions/<id>/pause` | No new entries. Open positions keep their stops, targets, trailing and square-off. |
| Resume | `POST /paper/sessions/<id>/resume` | Entries allowed again |
| Stop | `POST /paper/sessions/<id>/stop` | Closes open positions at the last close and ends the session |
| Reset | `POST /paper/reset` with `{"confirmation":"RESET PAPER"}` | Stops and archives every active session. Nothing is deleted, and the audit history stays intact. |

### Safeguards

- No new entries until 14 complete trading sessions and enough indicator warm-up are stored. The rejected signals are listed with the reason.
- One signal can create at most one position, even if candles or ticks are re-sent after a reconnection.
- Partial or incomplete live candles are never traded.
- Intraday positions are always flat at the session end.
