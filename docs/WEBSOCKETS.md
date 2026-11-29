# WebSocket reference

## Connecting

1. Open the socket. There are no tokens in the URL; URLs end up in proxy and server logs.
2. Within 5 seconds, send `{"type": "auth", "token": "<viewer or operator token>"}`.
3. The server replies with `AUTHENTICATED` (sequence 0) and then streams. A bad or late token closes the socket with code **4401**.

## Envelope

Every message has the same shape:

```json
{
  "event_id": "5c0e…",
  "event_type": "SIGNAL",
  "instrument": "NIFTY",
  "timeframe": "15m",
  "timestamp": "2026-11-27T09:45:00+00:00",
  "sequence": 1842,
  "payload": { }
}
```

`sequence` is strictly increasing within a stream. It is the id of the source row, so it survives server restarts.

## Reconnection and missed updates

- **Reconnect:** keep the last `sequence` you processed and reconnect with `?after=<sequence>`. The server replays everything newer, in order.
- **Gaps:** in the market and signal streams, sequence numbers come from table ids and can skip values that belong to other filters. Treat a value lower than one you already saw as out of order, and ignore it. For the backtest stream, sequence numbers are consecutive, so any gap means a missed update: reconnect.
- **Backoff:** recommended client delay is 1 s, 2 s, 4 s … capped at 30 s.

## Streams

| Path | Messages | Payload |
|---|---|---|
| `/ws/v1/market?after=` | Market and data events: `DATA_RECEIVED`, `CANDLE_VALIDATED`, `CANDLE_REJECTED`, `DATA_GAP_DETECTED`, `SESSION_MEMORY_UPDATED`, `INDICATOR_CALCULATED`, `PATTERN_DETECTED`, `PATTERN_CONFIRMED`, `PATTERN_INVALIDATED` | `source`, `status` and event metadata |
| `/ws/v1/signals?after=` | `SIGNAL` for every stored signal, aggregate and individual | `id, source, action, direction, decision, reference_price, quality_score, reasons` |
| `/ws/v1/backtests/{job_id}` | `BACKTEST_PROGRESS` on every status or progress change; closes after COMPLETED or FAILED; `NOT_FOUND` with code 4404 for an unknown job | `job_id, status, progress, error` |
| `/ws/v1/paper?after=` | Paper trade events: `SIMULATED_ENTRY`, `SL_UPDATED`, `TARGET_REACHED`, `SIMULATED_EXIT` (partial exits carry `partial: true`) | `session_id, trade_ref` and the event details (prices, quantities, reasons) |

Delivery comes from the database, polled every second. That way updates written by the worker process reach the dashboard without a separate message broker.
