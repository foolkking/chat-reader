"""Shared failures without loading a parser when handling another format."""


class CanJsonParseError(ValueError):
    pass


class CanJsonLimitError(CanJsonParseError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
