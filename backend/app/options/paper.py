"""Options view of a paper session: each closed index paper trade priced as the ITM call/put
the bot would have bought, with tiered lots and Zerodha charges.

Premiums are modelled (Black-Scholes from the stored India VIX), not real quotes, and a trade
with partial exits is priced at its average exit price and final exit time.
"""
import pandas as pd
from sqlalchemy import select

from app.data.calendar import ExchangeCalendar
from app.database import models as m
from app.database.repository import Repository
from app.options.backtest import OptionsConfig, option_trades, summarize

OPTIONS_REFERENCE_KEY = "options_reference"


NOTE = "Modelled premiums (Black-Scholes from India VIX), not real option quotes."


def load_reference(s, cfg: OptionsConfig | None = None) -> tuple[pd.Series, OptionsConfig]:
    """Stored India VIX series and an OptionsConfig with Kite's lot sizes and strike steps."""
    ref = Repository(s).get_setting(OPTIONS_REFERENCE_KEY)
    if not ref or not ref.get("vix_15m"):
        raise ValueError("no India VIX stored yet: log in to Kite (it is fetched after login) "
                         "or POST /providers/kite/options-reference")
    vix = pd.Series(ref["vix_15m"], dtype=float)
    vix.index = pd.to_datetime(vix.index, utc=True)
    vix = vix.sort_index()
    u = ref.get("underlyings", {})
    base = cfg or OptionsConfig()
    return vix, base.model_copy(update={
        "lot_size": {**base.lot_size, **{k: v["lot_size"] for k, v in u.items()}},
        "strike_step": {**base.strike_step, **{k: v["strike_step"] for k, v in u.items()}}})


def backtest_options(s, trades: list[dict], confidence: pd.Series, instrument: str,
                     capital: float, calendar: ExchangeCalendar, sessions: int) -> dict:
    """Options result for a finished backtest's trades (stored with the run). `sessions` is
    the number of trading sessions in the tested range (for trades per day)."""
    vix, cfg = load_reference(s)
    out = option_trades(trades, confidence, vix, instrument, cfg, capital,
                        lambda d: calendar.session_for(d) is not None)
    return {"note": NOTE, "summary": summarize(out, capital, sessions), "trades": out}


def session_options_view(s, session_id: int, calendar: ExchangeCalendar,
                         cfg: OptionsConfig | None = None) -> dict:
    row = s.get(m.PaperSession, session_id)
    if row is None:
        raise LookupError("paper session not found")
    vix, cfg = load_reference(s, cfg)
    trades = s.scalars(select(m.PaperTradeRow).where(
        m.PaperTradeRow.paper_session_id == session_id, m.PaperTradeRow.status == "CLOSED",
        m.PaperTradeRow.entry_time.is_not(None)).order_by(m.PaperTradeRow.entry_time)).all()
    conf, index_trades = {}, []
    for t in trades:
        sig = s.get(m.SignalRow, t.signal_id) if t.signal_id else None
        sig_time = pd.Timestamp(sig.signal_time if sig else t.entry_time)
        conf[sig_time] = sig.quality_score if sig and sig.quality_score is not None else 0.0
        index_trades.append({
            "trade_ref": t.trade_ref or str(t.id), "direction": 1 if t.direction == "LONG" else -1,
            "signal_time": sig_time, "entry_time": pd.Timestamp(t.entry_time),
            "exit_time": pd.Timestamp(t.exit_time), "entry_price": t.entry_price,
            "exit_price": t.exit_price, "initial_sl": t.initial_sl, "targets": t.targets,
            "exit_reason": "closed"})
    capital = float((row.config or {}).get("initial_capital", 1_000_000))
    out = option_trades(index_trades, pd.Series(conf, dtype=float), vix, row.instrument, cfg,
                        capital, lambda d: calendar.session_for(d) is not None)
    days = len({pd.Timestamp(t["entry_time"]).tz_convert("Asia/Kolkata").date() for t in out})
    return {"session_id": session_id, "instrument": row.instrument,
            "note": NOTE,
            "summary": summarize(out, capital, days), "trades": out}
