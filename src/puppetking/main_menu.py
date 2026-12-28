"""Notice that CK3 stayed on its main menu instead of loading the save, and say why.

``-loadsave`` first opens the main menu, then loads the save. ``debug.log`` shows both steps:
``Setting idler 'Frontend'``, then ``Setting idler 'Load Save'`` a few seconds later. When the
game gives up the load, it goes back to its menu, with a second ``Setting idler 'Frontend'``, and
stays there. Seen with Steam closed and a save that needs DLCs: ``error.log`` then lists them [T]
(CK3 1.21.2). Of the 59 launches that loaded their save, none went back to the menu.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable

_IDLER = re.compile(r"Setting idler '([^']*)'")
_MENU = "Frontend"
# Longest time measured from the menu to the load: 12 s, in 59 launches of which the slowest took
# 171 s to reach the menu [T]. The game can also write its lines late: in the same launches, the
# 4 KB after the line of the load were written at most 32 s after that of the menu.
_MENU_WAIT = 60.0
# A slow computer gets more: half the time that the game took to reach its menu, the first time.
# The time of a load that the game gave up is not part of it.
_MENU_WAIT_SHARE = 0.5
# When load_timeout ends first, a shorter stay is enough to blame the menu.
SHORT_WAIT = 30.0
# Two looks at the log are half a second apart. After a much longer gap, the computer slept or was
# stuck, and so was the game: that time does not count.
_LONGEST_GAP = 10.0

_STORE_ERROR = "Could not find item in store backend"
# What the save needs and the game does not have, in the language of the game [T], here without
# the control characters that the game writes around its icons and colors:
#     [12:53:04][E][...]: Error: "warning_icon! X Missing DLCs:!
#     indent_newline:2 • Coronations!
#     indent_newline:2 • Wards & Wardens!: }, near line: 546" in file: "" near line: 546
_MISSING_TITLE = re.compile(r'"warning_icon! X ([^"!]*)!\s*$')
_MISSING_NAME = re.compile(r"\s*indent_newline:\d+ • ([^!]+)!")
_CONTROL = re.compile(r"[\x00-\x1f]")
_NAMES_SHOWN = 5


class MainMenuWatch:
    """Tell from ``lines``, those of ``debug.log``, how long the game has been on its menu."""

    def __init__(self, lines: Callable[[], list[str]]):
        self._lines = lines
        self._started = self._looked = time.monotonic()
        self._next = 0
        self._since: float | None = None
        self._to_menu: float | None = None  # from the start to the first menu

    def seconds(self) -> float | None:
        """Seconds since the game opened its main menu, or ``None`` if it is elsewhere."""
        now = time.monotonic()
        gap, self._looked = now - self._looked, now
        if gap > _LONGEST_GAP:
            self._started += gap
            if self._since is not None:
                self._since += gap
        lines = self._lines()
        if len(lines) < self._next:  # debug.log was started again
            self._next, self._since, self._to_menu = 0, None, None
        for line in lines[self._next :]:
            if match := _IDLER.search(line):
                self._since = now if match[1] == _MENU else None
                if self._since is not None and self._to_menu is None:
                    self._to_menu = now - self._started
        self._next = len(lines)
        return None if self._since is None else now - self._since

    def is_stuck(self, at_least: float = _MENU_WAIT) -> bool:
        """Whether the game has been on its menu for too long to still load the save.

        A slow computer always gets more than ``at_least`` seconds.
        """
        seconds = self.seconds()
        if seconds is None or self._to_menu is None:
            return False
        return seconds > max(at_least, _MENU_WAIT_SHARE * self._to_menu)


def missing_items(error_lines: Iterable[str]) -> dict[str, list[str]]:
    """What ``error.log`` lists as missing for the save: names by title ("Missing DLCs")."""
    found: dict[str, list[str]] = {}
    names: list[str] | None = None
    for raw in error_lines:
        line = _CONTROL.sub("", raw)
        if title := _MISSING_TITLE.search(line):
            label = title[1].rstrip().removesuffix(":").rstrip()
            names = found.setdefault(label, [])
        elif names is not None:
            if not (name := _MISSING_NAME.match(line)):
                names = None
            elif name[1] not in names:
                names.append(name[1])
    return {title: listed for title, listed in found.items() if listed}


def explain(
    save: str, seconds: float, error_lines: Iterable[str], steam_runs: bool | None
) -> str:
    """Say that the game stayed on its main menu for ``seconds``, why, and what to do.

    ``steam_runs`` is ``None`` when Windows cannot tell.
    """
    error_lines = list(error_lines)
    parts = [f"the game stayed on its main menu for {seconds:.0f} s and did not load {save!r}."]
    missing = missing_items(error_lines)
    for title, names in missing.items():
        more = len(names) - _NAMES_SHOWN
        shown = ", ".join(names[:_NAMES_SHOWN]) + (f" and {more} more" if more > 0 else "")
        parts.append(f"The game says {title!r}: {shown}.")
    store_error = any(_STORE_ERROR in line for line in error_lines)
    if store_error and not missing:
        parts.append("The game could not check which DLCs you own.")
    explained = bool(missing) or store_error
    if explained and steam_runs is False:
        parts.append(
            "Steam is not running, and the game can then start without its DLCs: "
            "start Steam, sign in, and try again."
        )
    elif explained:
        parts.append(
            "Check that Steam is open and signed in with the account that owns the DLCs, and that "
            "what is missing is installed and enabled in the CK3 launcher."
        )
    else:
        parts.append("The logs do not say why.")
        if steam_runs is False:
            parts.append(
                "Steam is not running: if you own the game on Steam, start it, sign in, and try "
                "again."
            )
        parts.append(
            "Load this save by hand in CK3 to see the message of the game: it may need a DLC or a "
            "mod that is missing, or another version of the game."
        )
    return " ".join(parts)
