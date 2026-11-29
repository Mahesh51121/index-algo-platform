"""Explicit, confirmed and audited TEST/LIVE switching, plus a global pause."""
from app.config import Settings
from app.core.enums import AppMode, EventType
from app.core.exceptions import ConfigurationError
from app.core.logging import log_event
from app.database.repository import Repository


def confirmation_phrase(target: AppMode) -> str:
    return f"SWITCH TO {AppMode(target).value}"


def settings_for_mode(base: Settings, target: AppMode) -> Settings:
    """Re-validate the whole configuration for a mode. Live data flag follows the mode."""
    values = base.model_dump()
    values.update(app_mode=AppMode(target),
                  live_market_data_enabled=AppMode(target) is AppMode.LIVE)
    try:
        return Settings(_env_file=None, **values)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from None


class ModeManager:
    def __init__(self, repo: Repository, settings: Settings):
        self.repo, self.settings = repo, settings

    def initialise(self) -> AppMode:
        """The environment decides the boot mode; any difference from last run is recorded."""
        previous = self.repo.get_setting("mode")
        target = self.settings.app_mode
        if previous is None or previous["mode"] != target.value:
            self._record(previous and previous["mode"], target, "startup:environment")
        return target

    def current(self) -> AppMode:
        stored = self.repo.get_setting("mode")
        return AppMode(stored["mode"]) if stored else self.settings.app_mode

    def switch(self, target: AppMode, confirmation: str, actor: str) -> AppMode:
        target = AppMode(target)
        if confirmation != confirmation_phrase(target):
            self.repo.audit(actor, "MODE_CHANGE_REFUSED",
                            {"target": target.value, "reason": "confirmation"})
            raise ConfigurationError(f"confirmation must be exactly "
                                     f"'{confirmation_phrase(target)}'")
        settings_for_mode(self.settings, target)
        previous = self.current()
        if previous != target:
            self._record(previous.value, target, actor)
        return target

    def _record(self, previous: str | None, target: AppMode, actor: str) -> None:
        self.repo.set_setting("mode", {"mode": target.value})
        self.repo.audit(actor, EventType.MODE_CHANGED.value,
                        {"from": previous, "to": target.value})
        log_event(EventType.MODE_CHANGED, source=actor, previous=previous, new=target.value)

    def set_paused(self, paused: bool, actor: str) -> None:
        self.repo.set_setting("paused", {"paused": paused})
        self.repo.audit(actor, "PAUSED" if paused else "RESUMED", {})

    def paused(self) -> bool:
        stored = self.repo.get_setting("paused")
        return bool(stored and stored["paused"])
