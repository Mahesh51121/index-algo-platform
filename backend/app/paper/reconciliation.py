"""Cross-check the engine's saved state against the paper_trades table."""
from sqlalchemy import func, select

from app.database import models as m


def reconcile(session, paper: m.PaperSession) -> dict:
    state = paper.state or {}
    rows = session.scalars(select(m.PaperTradeRow).where(
        m.PaperTradeRow.paper_session_id == paper.id)).all()
    db_open = {r.trade_ref: r for r in rows if r.status == "OPEN"}
    st_open = {p["ref"]: p for p in state.get("positions", [])}
    issues = []
    for ref in sorted(set(db_open) ^ set(st_open)):
        issues.append(f"{ref}: open in {'database' if ref in db_open else 'engine'} only")
    for ref in set(db_open) & set(st_open):
        if abs(db_open[ref].current_sl - st_open[ref]["trail"]["current"]) > 1e-6:
            issues.append(f"{ref}: stop differs between database and engine")
    keys = session.execute(select(m.PaperTradeRow.entry_key, func.count()).where(
        m.PaperTradeRow.paper_session_id == paper.id).group_by(
        m.PaperTradeRow.entry_key).having(func.count() > 1)).all()
    issues += [f"duplicate entry for signal {k}" for k, _ in keys]
    realized_db = sum(r.realized_pnl for r in rows)
    realized_state = state.get("cash", paper.starting_capital) - paper.starting_capital
    if rows and abs(realized_db - realized_state) > 0.01:
        issues.append(f"realised P&L differs: database {realized_db:.2f}, "
                      f"engine {realized_state:.2f}")
    return {"session_id": paper.id, "consistent": not issues, "issues": issues,
            "open_positions": len(st_open), "trades": len(rows)}
