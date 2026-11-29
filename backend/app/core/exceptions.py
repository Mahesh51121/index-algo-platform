class PlatformError(Exception):
    """Base class for expected application errors."""


class ConfigurationError(PlatformError):
    pass


class DataValidationError(PlatformError):
    pass


class InsufficientHistoryError(PlatformError):
    pass


class CalendarCoverageError(PlatformError):
    """The exchange calendar has no verified data for a requested year."""


class ProviderError(PlatformError):
    pass


class ProviderAuthError(ProviderError):
    """Provider session missing or expired."""


class RealOrderBlockedError(PlatformError):
    """Raised when anything attempts a broker call that could change an order."""


class RiskValidationError(PlatformError):
    pass
