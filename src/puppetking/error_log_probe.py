"""Read the in-game date through ``error.log`` when ``debug.log`` has gone silent.

During long advances with the AI on, CK3 can stop writing its ``[D]`` lines to
``debug.log`` for the rest of the session, while the game keeps running and
``error.log`` still works (measured, CK3 1.21.1.1). The date probe and the end of a
reload are ``[D]`` lines, so another way to check them is needed.

A probe is a temporary effect file in ``<CK3 user directory>/run``. It asks in which of
several consecutive ranges the date is, and each answer is one marked line of
``error.log``. The ranges do not overlap, so exactly one answer is expected: a game that
ignores or misreads the question gives none or several, and the probe is refused. The
date is never read from a text that depends on the language of the game.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from . import dates
from .debug_log import DebugLog, LogTimeout
from .game import PilotError

if TYPE_CHECKING:
    from .game import Game

MARK = "PUPPETKING_DATE"
FILE_PREFIX = "puppetking_date_"
_ENTRY_RE = re.compile(r"\[\d+:\d+:\d+\]")
_COMMAND_TIMEOUT = 15.0
_FIRST_DAY = dates.to_days("1.1.1")
_LAST_DAY = dates.to_days("9999.12.31")
_MAX_RANGES = 160  # 3 probes find any date between _FIRST_DAY and _LAST_DAY
_DAILY_RANGES = 32  # one-day ranges right after the last known date


class DateRange(NamedTuple):
    """Absolute day indexes between which the date is, both included."""

    low: int
    high: int

    def __str__(self) -> str:
        if self.low == self.high:
            return dates.from_days(self.low)
        return f"{dates.from_days(self.low)} to {dates.from_days(self.high)}"


class ErrorLog(DebugLog):
    """Reader of ``error.log`` that leaves out the lines written for a probe."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self._dropping = False

    def read(self) -> list[str]:
        before = len(self.lines)
        new = super().read()
        if not new:
            return new
        before = len(self.lines) - len(new)  # the file may have been recreated
        entries: list[list[str]] = [[]]  # the first one continues the last entry read
        for line in new:
            if not line.strip():  # an entry can end with an empty line, written with the next one
                continue
            if _ENTRY_RE.match(line):
                entries.append([])
            entries[-1].append(line)
        kept = [] if self._dropping else entries[0]
        for entry in entries[1:]:
            self._dropping = _is_probe(entry)
            if not self._dropping:
                kept += entry
        self.lines[before:] = kept
        return kept


def _is_probe(entry: Sequence[str]) -> bool:
    return any(MARK in line or FILE_PREFIX in line for line in entry)


def _say(token: str, text: str) -> str:
    return f'error_log = "{MARK}|{token}|{text}"'


def range_lines(token: str, days: Sequence[int]) -> list[str]:
    """Return the effects that say in which range the date is.

    Range 0 is before ``days[0]``, range ``i`` starts at ``days[i - 1]`` and stops before
    ``days[i]``, and the last one has no end.
    """
    limits = [f"current_date >= {dates.from_days(day)}" for day in days]
    lines = []
    for number in range(len(limits) + 1):
        parts = []
        if number:
            parts.append(limits[number - 1])
        if number < len(limits):
            parts.append(f"NOT = {{ {limits[number]} }}")
        lines.append(f"if = {{ limit = {{ {' '.join(parts)} }} {_say(token, f'range={number}')} }}")
    return lines


def ladder(low: int, target: int) -> list[int]:
    """Return days to compare with while the date goes from ``low`` to ``target``.

    One day apart right after ``low``, so that a slow advance is seen moving, then wider
    apart up to ``target``. ``target`` is alone in its range.
    """
    days = set(range(low, min(low + _DAILY_RANGES, target)))
    step = max(1, -(-(target - low) // (_MAX_RANGES - _DAILY_RANGES)))
    days.update(range(low, target, step))
    return sorted({*days, target, target + 1})


class ErrorLogProbe:
    """Questions asked to one running game and answered in ``error.log``."""

    def __init__(self, game: Game) -> None:
        self._game = game
        self.last_file: str | None = None  # name of the last effect file sent to the game

    def _ask(self, token: str, body: Sequence[str], timeout: float) -> list[tuple[str, str]]:
        """Run ``body`` as an effect file; return the ``(word, value)`` pairs it wrote."""
        game = self._game
        if game.error_log is None:
            raise PilotError("reading error.log needs a game started by Game.launch")
        run_dir = game.guardian.user_dir / "run"
        path = run_dir / f"{FILE_PREFIX}{token}.txt"
        # Twice: the game can hold back the last line of a log until it writes another one.
        end = _say(token, "end=yes")
        text = "\n".join(
            ["# Written by Puppet King. Safe to delete once the game is closed.", *body, end, end]
        )
        log = DebugLog(game.error_log.path)  # its own reader: Game.errors() is left alone
        log.skip_existing()
        created = not run_dir.is_dir()
        try:
            try:
                run_dir.mkdir(exist_ok=True)
                with path.open("xb") as file:  # never replaces a file of the player
                    file.write((text + "\n").encode("utf-8-sig"))
            except OSError as exc:
                raise PilotError(f"could not write a date probe in {run_dir}: {exc}") from exc
            self.last_file = path.name
            game._run(f"run {path.name}", _COMMAND_TIMEOUT, probe=True)
            try:
                log.wait_for(
                    re.escape(f"{MARK}|{token}|end=yes"),
                    timeout,
                    start=0,
                    check_alive=game._ensure_alive,
                )
            except LogTimeout as exc:
                raise PilotError(
                    f"no answer in error.log within {timeout:.0f} s after 'run {path.name}'"
                ) from exc
        finally:
            with suppress(OSError):
                path.unlink(missing_ok=True)
            if created:
                with suppress(OSError):  # not empty: used by something else now
                    run_dir.rmdir()
        answers = []
        for line in log.lines:
            _, mark, rest = line.partition(f"{MARK}|{token}|")
            if mark:
                word, _, value = rest.strip().partition("=")
                if word != "end":
                    answers.append((word, value))
            elif path.name in line:
                raise PilotError(f"the game reported an error in a date probe: {line}")
        return answers

    def flush(self, timeout: float) -> None:
        """Send a command without effect, so that the game writes the lines it holds back."""
        self._ask(secrets.token_hex(4), [], timeout)

    # --- date ---
    def between(self, days: Sequence[int], timeout: float) -> DateRange | None:
        """Return the range of the date among ``days``, or ``None`` if it is outside them."""
        token = secrets.token_hex(4)
        answers = self._ask(token, range_lines(token, days), timeout)
        numbers = [value for word, value in answers if word == "range" and value.isdecimal()]
        if len(answers) != 1 or len(numbers) != 1 or int(numbers[0]) > len(days):
            raise PilotError(
                "the in-game date could not be read from error.log: expected one answer, "
                f"got {len(answers)}"
            )
        number = int(numbers[0])
        if number in (0, len(days)):
            return None
        return DateRange(days[number - 1], days[number] - 1)

    def toward(self, low: int, target: int, timeout: float) -> DateRange:
        """Return where the date is while it goes from ``low`` to ``target``.

        A date outside this path is searched for, and returned exactly.
        """
        found = self.between(ladder(low, target), timeout) if low <= target else None
        return found if found is not None else self.exact(timeout)

    def exact(self, timeout: float, expected: int | None = None) -> DateRange:
        """Return the exact date, asking first whether it is ``expected``."""
        if expected is not None:
            found = self.between([expected, expected + 1], timeout)
            if found is not None:
                return found
        low, high = _FIRST_DAY, _LAST_DAY
        while True:
            step = -(-(high - low + 1) // _MAX_RANGES)
            found = self.between([*range(low, high + 1, step), high + 1], timeout)
            if found is None:
                raise PilotError("the in-game date changed while it was read from error.log")
            low, high = found
            if low == high:
                return found

    # --- reload ---
    def set_mark(self, timeout: float) -> str:
        """Set a new global variable in the running game and return its name.

        Loading a save drops it, which proves that the game was really reloaded.
        """
        token = secrets.token_hex(4)
        name = f"puppetking_reload_{token}"
        body = [
            *_mark_lines(token, name, "before"),
            f"set_global_variable = {{ name = {name} value = 1 }}",
            *_mark_lines(token, name, "after"),
        ]
        answers = self._ask(token, body, timeout)
        if answers != [("before", "no"), ("after", "yes")]:
            raise PilotError(f"could not mark the running game before the reload: {answers}")
        return name

    def has_mark(self, name: str, timeout: float) -> bool:
        """Return whether the running game still holds the global variable ``name``."""
        token = secrets.token_hex(4)
        answers = self._ask(token, _mark_lines(token, name, "mark"), timeout)
        if answers not in ([("mark", "yes")], [("mark", "no")]):
            raise PilotError(f"unclear answer in error.log after the reload: {answers}")
        return answers == [("mark", "yes")]

    def clear_mark(self, name: str, timeout: float) -> None:
        """Remove the global variable ``name`` from the running game."""
        token = secrets.token_hex(4)
        body = [f"remove_global_variable = {name}", *_mark_lines(token, name, "mark")]
        if self._ask(token, body, timeout) != [("mark", "no")]:
            raise PilotError(f"global variable {name} could not be removed")


def _mark_lines(token: str, name: str, word: str) -> list[str]:
    return [
        f"if = {{ limit = {{ has_global_variable = {name} }} {_say(token, f'{word}=yes')} }}",
        f"else = {{ {_say(token, f'{word}=no')} }}",
    ]
