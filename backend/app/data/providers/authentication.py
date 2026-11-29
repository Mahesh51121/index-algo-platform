"""Kite login flow. Tokens stay in backend memory and are never returned or logged."""
from pydantic import SecretStr

from app.core.enums import EventType
from app.core.exceptions import ProviderAuthError
from app.core.logging import log_event


class KiteAuthManager:
    def __init__(self, client, api_secret: SecretStr | None, access_token: SecretStr | None = None):
        self._client, self._secret = client, api_secret
        self._token: SecretStr | None = None
        self.expired = False
        client.set_session_expiry_hook(self.mark_expired)
        if access_token and access_token.get_secret_value():
            self._set(access_token.get_secret_value())

    def _set(self, token: str) -> None:
        self._token, self.expired = SecretStr(token), False
        self._client.set_access_token(token)

    def login_url(self) -> str:
        return self._client.login_url()  # contains only the public api_key

    def complete_login(self, request_token: str) -> None:
        if not self._secret:
            raise ProviderAuthError("KITE_API_SECRET is not configured")
        try:
            data = self._client.generate_session(
                request_token, api_secret=self._secret.get_secret_value())
        except Exception as exc:  # do not propagate provider text that might echo credentials
            raise ProviderAuthError(f"Kite login failed ({type(exc).__name__})") from None
        self._set(data["access_token"])
        log_event(EventType.KITE_CONNECTED, source="kite_auth")

    def mark_expired(self) -> None:
        self.expired = True
        log_event(EventType.KITE_DISCONNECTED, source="kite_auth", status="session_expired")

    def logout(self) -> None:
        self._token = None
        self._client.set_access_token(None)

    @property
    def authenticated(self) -> bool:
        return self._token is not None and not self.expired

    def require_token(self) -> str:
        if not self.authenticated:
            raise ProviderAuthError("Kite session missing or expired; log in again")
        return self._token.get_secret_value()

    def status(self) -> dict:
        return {"authenticated": self.authenticated, "session_expired": self.expired}
