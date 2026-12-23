"""Tell whether the game can start from a save, by reading at most its first 4 KB.

``Game.launch`` and the commands that list or choose a save all ask this module, so their
answers cannot differ. Pure Python: nothing here needs Windows.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .save import _HEADER_PREFIX_LEN, _HEADER_RE, _ZIP_MAGIC

HEADER_SIZE = 4096
_DATE_RE = re.compile(rb"meta_date=(\d+\.\d+\.\d+)")


class SaveRefused(Exception):
    """The game cannot start from this save. ``reason`` is the message without the path."""

    def __init__(self, reason: str, path: Path | None = None) -> None:
        super().__init__(reason if path is None else f"{reason}: {path}")
        self.reason = reason


@dataclass(frozen=True)
class StartingSave:
    """A save the game can start from.

    ``date`` is ``None`` for a binary save (kind ``01``): only the running game can tell it.
    ``readable`` is ``False`` when ``Save.open`` refuses the header of the file.
    """

    path: Path
    kind: str | None
    date: str | None
    readable: bool


def read_header(path: str | Path) -> bytes:
    """Return the first 4 KB of a file, and read nothing more from the disk."""
    data = b""
    with open(path, "rb", buffering=0) as f:
        while len(data) < HEADER_SIZE and (chunk := f.read(HEADER_SIZE - len(data))):
            data += chunk
    return data


def _header_end(header: bytes) -> int | None:
    """Length of the ``SAV`` line, line feed included, or ``None`` without a valid one."""
    if _HEADER_RE.match(header[:_HEADER_PREFIX_LEN]) is None:
        return None
    rest = header[_HEADER_PREFIX_LEN:]
    for ending in (b"\n", b"\r\n"):
        if rest.startswith(ending):
            return _HEADER_PREFIX_LEN + len(ending)
    return None


def save_kind(header: bytes) -> str | None:
    """Return the lowercase two-hex-digit kind of the ``SAV`` line, or ``None`` without one."""
    match = _HEADER_RE.match(header[:_HEADER_PREFIX_LEN])
    if match is None or _header_end(header) is None:
        return None
    return match.group(2).decode("ascii").lower()


def header_date(header: bytes) -> str | None:
    """Return the ``meta_date`` written in plain text in ``header``, or ``None``."""
    match = _DATE_RE.search(header)
    return match.group(1).decode("ascii") if match else None


def _is_readable(header: bytes, size: int) -> bool:
    end = _header_end(header)
    if end is None:
        return False
    if header.startswith(_ZIP_MAGIC, end):
        return True
    return 0 < int(header[15:_HEADER_PREFIX_LEN], 16) <= size - end


def check_starting_save(path: str | Path) -> StartingSave:
    """Check that ``Game.launch`` can start from the save ``path``.

    Raises :class:`SaveRefused` when it cannot, or ``OSError`` when the file cannot be read.
    """
    path = Path(path)
    header = read_header(path)
    kind, date = save_kind(header), header_date(header)
    if kind == "01":
        return StartingSave(path, kind, None, readable=False)
    if kind == "03":
        raise SaveRefused(
            "Ironman save (kind 03, compressed binary): the game does not allow "
            "console commands in Ironman; make a save from a non-Ironman game"
        )
    if kind not in ("00", "02", None):
        raise SaveRefused(
            f"unsupported save kind {kind}: only kinds 00, 01 and 02 can be launched "
            "(measured on CK3 1.21.1.1)"
        )
    if date is None:
        raise SaveRefused(
            "not a CK3 save: no 'SAV' header and no meta_date"
            if kind is None
            else f"no meta_date found in the first 4 KB of this kind {kind} save",
            path,
        )
    return StartingSave(path, kind, date, readable=_is_readable(header, os.stat(path).st_size))


__all__ = [
    "SaveRefused",
    "StartingSave",
    "check_starting_save",
    "header_date",
    "read_header",
    "save_kind",
]
