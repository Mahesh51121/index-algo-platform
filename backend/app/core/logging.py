"""Structured JSON logging with secret redaction."""
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.core.enums import EventType

_SECRET_KEYS = re.compile(r"(secret|token|password|api_key|apikey|authorization)", re.I)
_SECRET_INLINE = re.compile(
    r"((?:access_token|request_token|api_secret|api_key|password)=|token\s+\w+:)[^&\s\"']+", re.I
)
# instrument_token is a public instrument identifier, not a credential.
_PUBLIC_KEYS = {"instrument_token"}


def redact(value: Any, key: str = "") -> Any:
    if key and key not in _PUBLIC_KEYS and _SECRET_KEYS.search(key):
        return "***"
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _SECRET_INLINE.sub(r"\1***", value)
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "logged_at": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        payload.update(getattr(record, "structured", {}))
        if record.exc_info:
            payload["exception"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)


def log_event(
    event_type: EventType,
    *,
    instrument: str | None = None,
    timeframe: str | None = None,
    timestamp: datetime | None = None,
    source: str = "system",
    ref: str | None = None,
    status: str = "ok",
    **metadata: Any,
) -> dict:
    event = {
        "event_type": event_type.value,
        "instrument": instrument,
        "timeframe": timeframe,
        "timestamp": (timestamp or datetime.now(timezone.utc)).isoformat(),
        "source": source,
        "ref": ref,
        "status": status,
        "metadata": redact(metadata),
    }
    logging.getLogger("platform.events").info(event_type.value, extra={"structured": event})
    return event
