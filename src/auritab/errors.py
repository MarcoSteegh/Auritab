"""Fouttypen met een stabiele foutcode voor CLI en IPC."""

from __future__ import annotations


class AuritabError(Exception):
    """Fout die netjes aan de gebruiker (of plugin) gemeld kan worden."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:  # pragma: no cover - triviale weergave
        return f"[{self.code}] {self.message}"
