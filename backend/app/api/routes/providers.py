from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import Principal, operator, viewer
from app.api.schemas import KiteConnect, KiteSync
from app.core.exceptions import ProviderAuthError, ProviderError

router = APIRouter(prefix="/providers", tags=["providers"])


def _kite(request: Request):
    return request.app.state.kite


@router.get("/status")
def status(request: Request, _: Principal = Depends(viewer)):
    return {"csv": {"available": True}, "kite": _kite(request).status()}


@router.get("/kite/status")
def kite_status(request: Request, _: Principal = Depends(viewer)):
    return _kite(request).status()


@router.get("/kite/login-url")
def login_url(request: Request, _: Principal = Depends(operator)):
    try:
        return {"login_url": _kite(request).login_url()}
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/kite/connect")
def connect(body: KiteConnect, request: Request, who: Principal = Depends(operator)):
    """Exchange a request_token (from the Kite login redirect) for a session on the server."""
    try:
        return _kite(request).connect(body.request_token, who.actor)
    except ProviderAuthError as exc:
        raise HTTPException(401, str(exc)) from None
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/kite/disconnect")
def disconnect(request: Request, who: Principal = Depends(operator)):
    try:
        return _kite(request).disconnect(who.actor)
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/kite/sync")
def sync(body: KiteSync, request: Request, who: Principal = Depends(operator)):
    try:
        return _kite(request).sync(body.instrument, body.timeframe, body.days, who.actor)
    except ProviderAuthError as exc:
        raise HTTPException(401, str(exc)) from None
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from None
