from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select

from app.api.deps import Principal, db, operator, viewer
from app.api.schemas import Scope, StrategyConfigPatch
from app.database import models as m
from app.database.repository import AnalysisRepository
from app.core.mode_manager import ModeManager
from app.services import load_with_benchmark
from app.strategies.registry import registry

router = APIRouter(prefix="/strategies", tags=["strategies"])


def _get(strategy_id: str):
    if strategy_id not in registry.ids():
        raise HTTPException(404, "unknown strategy")
    return registry.create(strategy_id)


@router.get("")
def list_strategies(session=Depends(db), _: Principal = Depends(viewer)):
    rows = session.execute(select(m.Strategy.code, m.StrategyConfig.instrument,
                                  m.StrategyConfig.timeframe, m.StrategyConfig.enabled,
                                  m.StrategyConfig.params)
                           .join(m.StrategyConfig, m.StrategyConfig.strategy_id == m.Strategy.id)
                           ).all()
    configs: dict = {}
    for code, inst, tf, enabled, params in rows:
        configs.setdefault(code, []).append({"instrument": inst, "timeframe": tf,
                                             "enabled": enabled, "params": params})
    return [{**registry.create(s).describe(), "configs": configs.get(s, [])}
            for s in registry.ids()]


@router.get("/{strategy_id}")
def get_strategy(strategy_id: str, _: Principal = Depends(viewer)):
    return _get(strategy_id).describe()


@router.patch("/{strategy_id}/config")
def patch_config(strategy_id: str, body: StrategyConfigPatch, session=Depends(db),
                 who: Principal = Depends(operator)):
    _get(strategy_id)
    try:
        params = registry.create(strategy_id, body.params).params
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    repo = AnalysisRepository(session)
    version = repo.save_strategy_config(strategy_id, body.instrument.value, body.timeframe.value,
                                        body.enabled, params)
    repo.audit(who.actor, "STRATEGY_CONFIG_CHANGED",
               {"strategy": strategy_id, "instrument": body.instrument.value,
                "timeframe": body.timeframe.value, "enabled": body.enabled, **version})
    return {"strategy": strategy_id, "params": params, "enabled": body.enabled, **version}


@router.post("/{strategy_id}/evaluate")
def evaluate(strategy_id: str, body: Scope, request: Request, session=Depends(db),
             _: Principal = Depends(operator)):
    _get(strategy_id)
    repo = AnalysisRepository(session)
    if ModeManager(repo, request.app.state.settings).paused():
        raise HTTPException(409, "system is paused: no new signals are generated")
    cfg = repo.strategy_config(strategy_id, body.instrument.value, body.timeframe.value)
    strategy = registry.create(strategy_id, cfg.params if cfg else None)
    df, bench = load_with_benchmark(repo, body.instrument, body.timeframe.value, body.start,
                                    body.end)
    if df.empty:
        raise HTTPException(409, "no stored candles for this selection")
    signal = strategy.evaluate(df, bench, request.app.state.calendar)
    signal_id = repo.save_signal(signal, "INDIVIDUAL")
    return {"signal_id": signal_id, **signal.model_dump(mode="json")}


@router.get("/{strategy_id}/performance")
def performance(strategy_id: str, session=Depends(db), _: Principal = Depends(viewer)):
    _get(strategy_id)
    rows = session.execute(select(m.BacktestRun.job_id, m.BacktestRun.created_at,
                                  m.BacktestRun.config, m.BacktestMetric.metrics)
                           .join(m.BacktestMetric, m.BacktestMetric.run_id == m.BacktestRun.id)
                           .where(m.BacktestMetric.scope == strategy_id)
                           .order_by(m.BacktestRun.id.desc()).limit(20)).all()
    return {"strategy": strategy_id,
            "backtests": [{"job_id": j, "created_at": c, "instrument": cfg["instrument"],
                           "timeframe": cfg["timeframe"], "metrics": met}
                          for j, c, cfg, met in rows],
            "paper": "paper-trading statistics are produced by the paper engine (Phase 7)"}
