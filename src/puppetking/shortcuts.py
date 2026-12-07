"""Parse CK3 shortcut definitions from ``game/gui/shortcuts.shortcuts``."""

from __future__ import annotations

import re
from pathlib import Path

_SHORTCUT_LINE = re.compile(r'^([A-Za-z0-9_.\-]+)\s*=\s*"([^"]*)"$')


def shortcuts_file() -> Path:
    """Return the path to ``game/gui/shortcuts.shortcuts`` relative to ``ck3.exe``."""
    from . import game

    return game.find_exe().parent.parent / "game" / "gui" / "shortcuts.shortcuts"


def read_shortcuts(path: Path) -> dict[str, str]:
    """Read ``name = "value"`` entries, ignoring ``#`` comments and blank lines.

    When a shortcut name appears more than once, the first definition wins.
    """
    table: dict[str, str] = {}
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = _SHORTCUT_LINE.match(line)
        if not match:
            continue
        name, value = match.group(1), match.group(2)
        if name not in table:
            table[name] = value
    return table
