"""Group ``error.log`` lines that say the same thing, and tell which mods hold the file.

This module is pure Python (no Windows, pytest, or ``puppetking.game`` imports).

Only one form of file reference is measured, ``in file: "<path>"`` ``[T]`` (CK3 1.21.1.1).
An error written in another form is kept whole and has no file and no mod.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from .mods import named_file

_TIME_RE = re.compile(r"^\[\d{1,2}:\d{2}:\d{2}\]")
_SOURCE_LINE_RE = re.compile(r"(\.cpp):\d+")
_LINE_NUMBER_RE = re.compile(r"\b(line:?\s*)\d+", re.IGNORECASE)


@dataclass(frozen=True)
class ErrorGroup:
    """Errors of one load that share the same signature.

    ``example`` is the first of them, whole. ``mods`` lists every tested mod that holds
    ``file``: being listed does not mean that the mod causes the error.
    """

    signature: str
    example: str
    count: int
    file: str | None = None
    mods: tuple[str, ...] = ()


def split_entries(lines: Iterable[str]) -> list[str]:
    """Join each ``error.log`` line that starts with a time with the lines that follow it.

    Lines written before the first time are entries of their own. Blank lines are dropped.
    """
    entries: list[str] = []
    timed = False
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        if _TIME_RE.match(line):
            timed = True
            entries.append(line)
        elif timed:
            entries[-1] += "\n" + line
        else:
            entries.append(line)
    return entries


def without_time(entry: str) -> str:
    """The entry without the ``[hh:mm:ss]`` at its start."""
    return _TIME_RE.sub("", entry, count=1).strip()


def signature(entry: str) -> str:
    """What identifies an error from one launch to the next.

    The time and the line numbers are left out, so that an error keeps its signature when
    lines are added above it in the same file.
    """
    text = _SOURCE_LINE_RE.sub(r"\1:#", without_time(entry))
    return _LINE_NUMBER_RE.sub(r"\1#", text)


def group_errors(
    lines: Iterable[str], mod_dirs: Mapping[str, Path] | None = None
) -> list[ErrorGroup]:
    """Group ``error.log`` lines by signature, in order of first appearance.

    ``mod_dirs`` maps the descriptor of each tested mod to its folder.
    """
    groups: dict[str, ErrorGroup] = {}
    for entry in split_entries(lines):
        key = signature(entry)
        known = groups.get(key)
        if known is not None:
            groups[key] = replace(known, count=known.count + 1)
            continue
        file = named_file(entry)
        holders = (
            tuple(mod for mod, folder in (mod_dirs or {}).items() if (folder / file).is_file())
            if file is not None
            else ()
        )
        groups[key] = ErrorGroup(key, entry, 1, file, holders)
    return list(groups.values())
