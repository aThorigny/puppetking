"""Exceptions raised while reading, parsing, or navigating Paradox save files.

This module has no internal imports so lightweight modules such as
:mod:`puppetking.paradox_text` can use it without pulling in Windows-only code.
"""

from __future__ import annotations

__all__ = [
    "SaveError",
    "SaveFormatError",
    "SavePathError",
]


class SaveError(Exception):
    """Base error for Paradox save parsing and lookup failures."""


class SaveFormatError(SaveError):
    """Raised when Paradox text or container bytes are malformed."""

    def __init__(self, message: str, offset: int | None = None) -> None:
        self.offset: int | None = offset
        full = f"{message} (at byte offset {offset})" if offset is not None else message
        super().__init__(full)


class SavePathError(SaveError, LookupError):
    """Raised when a key or path lookup in a parsed save block is ambiguous or invalid."""
