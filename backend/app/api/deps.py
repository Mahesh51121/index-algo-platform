"""Dependencies: database sessions and role-aware bearer-token authentication."""
import hmac
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.database.session import transaction

bearer = HTTPBearer(auto_error=False)
ROLE_RANK = {"viewer": 1, "operator": 2}


@dataclass(frozen=True)
class Principal:
    role: str

    @property
    def actor(self) -> str:
        return f"api:{self.role}"


def role_for_token(settings, token: str | None) -> str | None:
    if not token:
        return None
    for role, secret in (("operator", settings.api_operator_token),
                         ("viewer", settings.api_viewer_token)):
        if secret and secret.get_secret_value() and hmac.compare_digest(
                token.encode(), secret.get_secret_value().encode()):
            return role
    return None


def require(role: str):
    def check(request: Request,
              creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Principal:
        got = role_for_token(request.app.state.settings, creds.credentials if creds else None)
        if got is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "valid bearer token required",
                                headers={"WWW-Authenticate": "Bearer"})
        if ROLE_RANK[got] < ROLE_RANK[role]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"{role} role required")
        return Principal(got)
    return check


viewer = require("viewer")
operator = require("operator")


def db(request: Request):
    with transaction(request.app.state.session_factory) as session:
        yield session
