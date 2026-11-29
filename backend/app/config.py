"""Central, validated configuration (spec section 4.1). Invalid combinations fail at startup."""
from functools import lru_cache

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.enums import AppMode, Instrument, Timeframe


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_mode: AppMode = AppMode.TEST
    backtest_enabled: bool = True
    live_market_data_enabled: bool = False
    paper_trading_enabled: bool = True
    strategy_engine_enabled: bool = True
    pattern_detection_enabled: bool = True
    candlestick_detection_enabled: bool = True
    signal_aggregation_enabled: bool = True
    risk_engine_enabled: bool = True
    kite_data_provider_enabled: bool = False
    broker_order_execution_enabled: bool = False  # permanently false
    minimum_trading_sessions: int = 14
    default_instrument: Instrument = Instrument.NIFTY
    default_timeframe: Timeframe = Timeframe.M15

    # repr=False: connection URLs may embed passwords.
    database_url: str = Field("postgresql+psycopg://algo:algo@localhost:5432/algo", repr=False)
    redis_url: str | None = Field(None, repr=False)
    log_level: str = "INFO"
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:8080"]

    kite_api_key: SecretStr | None = None
    kite_api_secret: SecretStr | None = None
    kite_access_token: SecretStr | None = None

    # Dashboard API authentication (bearer tokens). Empty = endpoints refuse all requests.
    api_viewer_token: SecretStr | None = None
    api_operator_token: SecretStr | None = None

    @model_validator(mode="after")
    def _validate(self):
        errors: list[str] = []
        if self.broker_order_execution_enabled:
            errors.append(
                "BROKER_ORDER_EXECUTION_ENABLED must be false: this platform has no real-order path"
            )
        if self.minimum_trading_sessions < 14:
            errors.append("MINIMUM_TRADING_SESSIONS cannot be below 14")
        if self.app_mode is AppMode.TEST and self.live_market_data_enabled:
            errors.append("TEST mode is incompatible with LIVE_MARKET_DATA_ENABLED=true")
        if self.app_mode is AppMode.LIVE:
            for name in ("live_market_data_enabled", "kite_data_provider_enabled",
                         "strategy_engine_enabled", "risk_engine_enabled"):
                if not getattr(self, name):
                    errors.append(f"LIVE mode requires {name.upper()}=true")
        if self.kite_data_provider_enabled and not (self.kite_api_key and
                                                    self.kite_api_key.get_secret_value()):
            errors.append("KITE_DATA_PROVIDER_ENABLED=true requires KITE_API_KEY")
        if self.paper_trading_enabled and not self.risk_engine_enabled:
            errors.append("PAPER_TRADING_ENABLED requires RISK_ENGINE_ENABLED=true")
        if self.signal_aggregation_enabled and not self.strategy_engine_enabled:
            errors.append("SIGNAL_AGGREGATION_ENABLED requires STRATEGY_ENGINE_ENABLED=true")
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def public_dict(self) -> dict:
        """Configuration that is safe to return from the API or persist with a run."""
        secret = {"kite_api_key", "kite_api_secret", "kite_access_token",
                  "api_viewer_token", "api_operator_token", "database_url", "redis_url"}
        return self.model_dump(mode="json", exclude=secret)


@lru_cache
def get_settings() -> Settings:
    return Settings()
