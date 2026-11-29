from html import escape
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse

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
        return {"login_url": _kite(request).begin_login()}
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/kite/connect")
def connect(body: KiteConnect, request: Request, who: Principal = Depends(operator)):
    """Exchange a request_token (from the Kite login redirect) for a session on the server."""
    try:
        out = _kite(request).connect(body.request_token, who.actor)
        request.app.state.after_kite_connect()
        return out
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


@router.post("/kite/options-reference")
def options_reference(request: Request, days: int = 220, who: Principal = Depends(operator)):
    """Download India VIX history and NFO option lot sizes / strike steps / expiries."""
    if not 1 <= days <= 2000:
        raise HTTPException(422, "days must be between 1 and 2000")
    try:
        return _kite(request).sync_options_reference(days, who.actor)
    except ProviderAuthError as exc:
        raise HTTPException(401, str(exc)) from None
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from None


_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Kite login</title>
<body style="font-family:system-ui,sans-serif;max-width:560px;margin:48px auto;padding:0 16px;line-height:1.5">
<h1 style="font-size:20px">{title}</h1>
<p>{reason}</p>
{token_block}
<p>You can close this tab; the dashboard tab updates by itself.</p>
</body>"""


def _page(title: str, reason: str, status: int = 200, token_block: str = "") -> HTMLResponse:
    return HTMLResponse(_PAGE.format(title=escape(title), reason=escape(reason),
                                     token_block=token_block), status_code=status)


@router.get("/kite/callback", include_in_schema=True)
def callback(request: Request, request_token: str | None = None, state: str | None = None,
             status: str | None = None):
    """Redirect target for the Kite login (set it as the app's redirect URL in the Kite
    developer console). No dashboard token can ride on Kite's redirect, so instead the login
    must carry the one-time state issued by /kite/login-url to an operator."""
    kite = _kite(request)
    if status == "cancelled" or not request_token:
        return _page("Kite login cancelled", "No request token arrived, so nothing changed.", 400)
    if not kite.consume_state(state):
        # Not started from this dashboard, expired (10 minutes), or Kite did not echo the
        # state: nothing is exchanged. The operator can still paste the token on Overview.
        block = ("<p>If you did start this login from the dashboard, copy this request token "
                 "and paste it into <strong>Overview → Zerodha Kite → request_token</strong> "
                 f"within a few minutes:</p><pre style='white-space:pre-wrap;background:#eee;"
                 f"padding:8px'>{escape(request_token)}</pre>")
        return _page("Kite login could not be completed automatically",
                     "This login was not started from the dashboard in the last 10 minutes, so "
                     "it was not used.", 400, block)
    try:
        kite.connect(request_token, "operator:kite-login")
    except ProviderError as exc:
        return _page("Kite login failed", str(exc)[:200], 400)
    request.app.state.after_kite_connect()
    return _page("Connected to Kite", "The backend now holds today's Kite session. It is "
                 "filling any history missed since the last run and, in LIVE mode, restarting "
                 "the live feed for your live paper sessions.")
