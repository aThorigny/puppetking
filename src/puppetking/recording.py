"""Find out which console commands a person typed, from the files the game writes.

Two files are followed, because neither is enough on its own (see
``docs/measured-facts.md``):

- ``console_history.txt`` is written at once, but a command typed twice in a row is
  there only once, and it holds no reply;
- ``logs/debug.log`` has every repetition and the replies, but some lines are held back
  while the game is paused, and an open event window can silence it completely.

:func:`merge` puts them together. Whatever could not be confirmed becomes a
:class:`Note`, so that a recording never looks more complete than it is. Nothing here
launches the game, types anything, or imports a Windows-only module.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import dates

__all__ = [
    "Entry",
    "HistoryFollower",
    "Loaded",
    "LogFollower",
    "Note",
    "check_dates",
    "days_of",
    "expected_date",
    "merge",
    "save_name_of",
    "without_probes",
]

_COMMAND_RE = re.compile(r"Running console command: (.*)$")
_REPLY_RE = re.compile(r"\]: (console_\w+): (.*)$")
_IDLER_RE = re.compile(r"Setting idler '([^']*)'")
_IN_GAME = "In Game"
_SUCCESS = "console_success"


@dataclass
class Entry:
    """One command typed in the console.

    ``reply`` is the text of the console reply when ``debug.log`` had one, and
    ``refused`` is true when the game did not report a success. ``saved_date`` is the
    in-game date of the file written by a ``save`` command, when it could be read.
    """

    command: str
    reply: str | None = None
    refused: bool = False
    saved_date: str | None = None


@dataclass(frozen=True)
class Note:
    """Something missing or doubtful at this place of the recording."""

    text: str


@dataclass(frozen=True)
class Loaded:
    """The player loaded a save or left the map (``debug.log`` changed idler)."""


Item = Entry | Note | Loaded


def _same(a: str, b: str) -> bool:
    return a.split() == b.split()


def days_of(command: str) -> int | None:
    """Days of a ``tick_day`` command, or ``None`` when it is not one or is malformed."""
    words = command.split()
    if len(words) == 2 and words[0].casefold() == "tick_day" and re.fullmatch(r"[0-9]+", words[1]):
        return int(words[1]) or None
    return None


def save_name_of(command: str) -> str | None:
    """Name given to a ``save`` command, or ``None``."""
    word, _, rest = command.strip().partition(" ")
    return rest.strip() or None if word.casefold() == "save" else None


# --- console_history.txt -------------------------------------------------------
def _added(old: list[str], new: list[str]) -> list[str | None]:
    """Commands added between two states of the history; ``None`` marks a lost part.

    Only the end of the file is known to change. How the game shortens a long history,
    and whether it moves an older identical line, is not measured: both are handled.
    """
    if new[: len(old)] == old:
        return list(new[len(old) :])
    if not new or old[: len(new)] == new:
        return [None]
    last = new[-1]
    for index, line in enumerate(old):
        if line == last and old[:index] + old[index + 1 :] == new[:-1]:
            return [last]
    for size in range(min(len(old), len(new)), 0, -1):
        if old[-size:] == new[:size]:
            return list(new[size:])
    return [None, last]


class HistoryFollower:
    """Follow ``console_history.txt``. Create it before the game is launched."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        #: Commands typed since the start; ``None`` where some may be missing.
        self.commands: list[str | None] = []
        self._text = self._read() or ""
        self._lines = self._split(self._text)
        self._candidate: str | None = None
        #: Last command of the earlier sessions: the game does not write it again.
        self.last_before = self._lines[-1] if self._lines else None

    def _read(self) -> str | None:
        try:
            return self.path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return None

    @staticmethod
    def _split(text: str) -> list[str]:
        return [line.strip() for line in text.split("\n") if line.strip()]

    def poll(self) -> list[str]:
        """Read the file and return the new commands.

        A change is used once two reads in a row agree, so a file caught while the game
        is writing it is not mistaken for a shorter history.
        """
        text = self._read()
        if text is None or text == self._text:
            self._candidate = None
            return []
        if text != self._candidate:
            self._candidate = text
            return []
        lines = self._split(text)
        added = _added(self._lines, lines)
        self._text, self._lines, self._candidate = text, lines, None
        self.commands.extend(added)
        return [command for command in added if command is not None]


# --- debug.log -------------------------------------------------------------------
class LogFollower:
    """Pick the console commands, their replies and the loaded saves in ``debug.log``."""

    def __init__(self) -> None:
        self.events: list[Entry | Loaded] = []
        self._waiting: Entry | None = None  # command whose reply was not read yet

    def feed(self, lines: Iterable[str]) -> bool:
        """Read more lines; return whether they changed anything."""
        changed = False
        for line in lines:
            if match := _COMMAND_RE.search(line):
                self._waiting = None
                if match.group(1).strip():
                    self._waiting = Entry(match.group(1).strip())
                    self.events.append(self._waiting)
                    changed = True
            elif match := _IDLER_RE.search(line):
                away = match.group(1) != _IN_GAME
                if away and not (self.events and isinstance(self.events[-1], Loaded)):
                    self.events.append(Loaded())
                    self._waiting = None
                    changed = True
            elif self._waiting is not None and (match := _REPLY_RE.search(line)):
                self._waiting.reply = match.group(2).rstrip()
                self._waiting.refused = match.group(1) != _SUCCESS
                self._waiting = None
                changed = True
        return changed


def without_probes(
    items: Sequence[Any], probes: Sequence[str], *, at_end: bool
) -> list[Any]:
    """Remove the commands Puppet King sent itself, before or after the recording."""
    left = list(reversed(items)) if at_end else list(items)
    for probe in reversed(probes) if at_end else probes:
        for index, item in enumerate(left):
            command = item.command if isinstance(item, Entry) else item
            if isinstance(command, str):
                if _same(command, probe):
                    del left[index]
                break
    return list(reversed(left)) if at_end else left


# --- both together -----------------------------------------------------------------
def _pairs(history: Sequence[str | None], log: Sequence[Entry | Loaded]) -> dict[int, int]:
    """Longest common subsequence: index in ``log`` -> index in ``history``."""

    def equal(i: int, j: int) -> bool:
        command, event = history[i], log[j]
        return command is not None and isinstance(event, Entry) and _same(command, event.command)

    start = 0
    while start < min(len(history), len(log)) and equal(start, start):
        start += 1
    found = {index: index for index in range(start)}
    rows, columns = len(history) - start, len(log) - start
    best = [[0] * (columns + 1) for _ in range(rows + 1)]
    for i in range(rows - 1, -1, -1):
        for j in range(columns - 1, -1, -1):
            if equal(start + i, start + j):
                best[i][j] = best[i + 1][j + 1] + 1
            else:
                best[i][j] = max(best[i + 1][j], best[i][j + 1])
    i = j = 0
    while i < rows and j < columns:
        if equal(start + i, start + j):
            found[start + j] = start + i
            i, j = i + 1, j + 1
        elif best[i + 1][j] >= best[i][j + 1]:
            i += 1
        else:
            j += 1
    return found


_SILENT = " because it was silent"
_NOT_IN_LOG = (
    "debug.log has no trace of the next command{why}: its reply is unknown, and it was maybe "
    "typed several times in a row"
)
_NONE_IN_LOG = (
    "debug.log shows none of the commands{why}: replies are unknown, and a command "
    "typed several times in a row is here only once"
)
_NO_REPLY = "debug.log went silent before the reply to the next command: it is unknown"


def merge(
    history: Sequence[str | None],
    log: Sequence[Entry | Loaded],
    *,
    last_before: str | None = None,
    saved_dates: Mapping[int, str] | None = None,
    end_logged: bool | None = None,
) -> list[Item]:
    """Commands in the order they were typed, with a :class:`Note` at each doubtful place.

    A command makes the game write every line it was holding back. So a command missing
    from ``debug.log`` was typed during a silence if a later one is there, or if the game
    confirmed the date probe sent at the end. ``end_logged`` says whether ``debug.log``
    shows that probe, or is ``None`` if it was not confirmed: the cause is then unknown.

    ``last_before`` is the last command of ``console_history.txt`` before the recording:
    typing it again first is normal, and only ``debug.log`` shows it. ``saved_dates``
    gives the date of the saves made by the commands of ``history``, by index.
    """
    saved_dates = saved_dates or {}
    logged = [event for event in log if isinstance(event, Entry)]
    typed = [command for command in history if command is not None]
    pairs = _pairs(history, log)
    items: list[Item] = []
    if typed and not logged:
        items.append(Note(_NONE_IN_LOG.format(why="" if end_logged is None else _SILENT)))
    position = 0
    no_reply: int | None = None  # place in items of the last command logged without a reply
    previous = last_before
    missed_by_history = False

    def only_in_history(end: int, silent: bool) -> None:
        nonlocal position, previous, no_reply
        for index in range(position, end):
            command = history[index]
            if command is None:
                items.append(
                    Note("console_history.txt was cut or replaced: commands may be missing here")
                )
                continue
            if silent and no_reply is not None:
                items.insert(no_reply, Note(_NO_REPLY))
                no_reply = None
            if logged:
                items.append(Note(_NOT_IN_LOG.format(why=_SILENT if silent else "")))
            items.append(Entry(command, saved_date=saved_dates.get(index)))
            previous = command
        position = end

    for index, event in enumerate(log):
        if isinstance(event, Loaded):
            items.append(event)
            no_reply = None
            continue
        saved_date = None
        if index in pairs:
            only_in_history(pairs[index], silent=True)
            saved_date = saved_dates.get(pairs[index])
            position = pairs[index] + 1
        else:
            following = log[index + 1] if index + 1 < len(log) else None
            repeated = (previous is not None and _same(previous, event.command)) or (
                isinstance(following, Entry) and _same(following.command, event.command)
            )
            missed_by_history = missed_by_history or not repeated
        no_reply = len(items) if event.reply is None else None
        items.append(replace(event, saved_date=saved_date))
        previous = event.command
    only_in_history(len(history), silent=end_logged is not None)
    if end_logged is False and no_reply is not None:
        items.insert(no_reply, Note(_NO_REPLY))
    if missed_by_history:
        items.insert(
            0,
            Note(
                "console_history.txt does not show all the commands of debug.log: "
                "the two files could not confirm each other"
            ),
        )
    return items


# --- dates ---------------------------------------------------------------------------
def _plural(days: int) -> str:
    return f"{days} day{'s' if days > 1 else ''}"


def _follow_dates(items: Sequence[Item], start: str | None) -> tuple[list[Item], int | None]:
    """Compare each date read with the typed ``tick_day``; also return the last day expected."""
    result: list[Item] = []
    expected = dates.to_days(start) if start is not None else None
    for item in items:
        if isinstance(item, Loaded):
            expected = None
        elif isinstance(item, Entry):
            if item.command.split()[0].casefold() == "tick_day":
                days = days_of(item.command)
                expected = expected + days if expected is not None and days else None
            elif item.saved_date is not None:
                actual = dates.to_days(item.saved_date)
                if expected is not None and actual > expected:
                    result.append(_unrecorded_days(actual - expected, "before the next save"))
                if expected is None or actual > expected:
                    expected = actual
                elif actual < expected:
                    result.append(
                        Note(
                            f"the next save was made on {item.saved_date}, before the typed days "
                            f"had all passed ({dates.from_days(expected)}); a replay waits for them"
                        )
                    )
        result.append(item)
    return result, expected


def _unrecorded_days(days: int, where: str) -> Note:
    return Note(
        f"{_plural(days)} passed {where} without a command (game not paused?): "
        f"to replay them, advance {_plural(days)} where it happened"
    )


def expected_date(items: Sequence[Item], start: str | None) -> str | None:
    """Date the game should be at after ``items``, or ``None`` when it cannot be known."""
    _, expected = _follow_dates(items, start)
    return None if expected is None else dates.from_days(expected)


def check_dates(
    items: Sequence[Item], start: str | None, end: str | None, *, finished: bool = True
) -> list[Item]:
    """Add a :class:`Note` wherever the game date does not match the typed commands.

    ``end`` is the date read when the recording stopped, ``None`` if it could not be
    read. With ``finished=False``, the end of the recording is not judged yet.
    """
    kept = list(items)
    while kept and isinstance(kept[-1], Loaded):
        kept.pop()  # nothing was typed after it
    cut = len(kept) < len(items)
    result, expected = _follow_dates(kept, start)
    if not finished:
        return result
    if end is None or cut:
        result.append(
            Note(
                "the end of the recording could not be checked: days passed without a command "
                "or a last command typed several times in a row may be missing"
            )
        )
    elif expected is not None:
        difference = dates.to_days(end) - expected
        if difference > 0:
            result.append(_unrecorded_days(difference, "before the end of the recording"))
        elif difference < 0:
            result.append(
                Note(
                    f"the game was on {end} at the end, but the typed days lead to "
                    f"{dates.from_days(expected)}: {_plural(-difference)} did not pass"
                )
            )
    else:
        result.append(
            Note(
                "the date at the end could not be compared with the typed commands (a save was "
                "loaded, or a tick_day had no number of days): days passed while the game was "
                "not paused may be missing"
            )
        )
    return result
