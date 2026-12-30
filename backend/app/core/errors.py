"""Typed application exceptions."""


class AppError(Exception):
    """Base application error carrying machine code, retryability, and HTTP status."""

    code: str = "internal_error"
    retryable: bool = False
    http_status: int = 500

    def __init__(
        self,
        message: str = "",
        *,
        code: str | None = None,
        retryable: bool | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message or self.code)
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        if http_status is not None:
            self.http_status = http_status


class DatabaseUnavailable(AppError):  # noqa: N818
    """Raised when Postgres is unconfigured or unreachable."""

    code = "database_unavailable"
    retryable = True
    http_status = 503
