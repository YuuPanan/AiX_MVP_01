class BusinessError(Exception):
    """A known business rejection, translated by the HTTP or CLI entry point."""

    def __init__(self, status_code: int, detail: str, *, headers: dict[str, str] | None = None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.headers = headers
