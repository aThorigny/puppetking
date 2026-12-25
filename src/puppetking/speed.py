"""Measure how many in-game days pass per second.

The duration is read from the clock written on each line of ``debug.log``, not
from the time ``Game.advance()`` takes: confirming a command takes 6 to 7 s,
which would hide the speed of the game. The measure starts at the line of the
``tick_day`` command and ends at the last date probe answered while the days were
still passing. The end of the advance itself is not used, because it is only
known a few seconds later.

The clock of the log counts whole seconds, so the measured duration may be wrong
by up to one second either way. ``Speed.low`` and ``Speed.high`` give that
reading error only, not how much the speed changes from one run to the next.
Whether the log clock and the probes themselves change the measure has not been
checked in the game yet ``[?]``.

CK3 can stop writing its normal lines to ``debug.log`` for the rest of the session. The
speed then cannot be measured until the game is launched again.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import dates

if TYPE_CHECKING:
    from .game import Game

MIN_SECONDS = 20
"""Shortest accepted measure: one second of reading error is then at most about 5 %."""

_CLOCK = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]")
_DATE = re.compile(r"DATE: yes - (\d+\.\d+\.\d+)")
_DAY_SECONDS = 86_400
_SILENT = (
    "the speed could not be measured: debug.log is silent; launch the game again to measure it"
)


class SpeedError(RuntimeError):
    """Raised when the speed cannot be measured well enough."""


@dataclass(frozen=True)
class Speed:
    """In-game days passed in a number of real seconds."""

    days: int
    seconds: int

    @property
    def days_per_second(self) -> float:
        """Average speed over the measure."""
        return self.days / self.seconds

    @property
    def low(self) -> float:
        """Lowest speed allowed by the reading error of the log clock."""
        return self.days / (self.seconds + 1)

    @property
    def high(self) -> float:
        """Highest speed allowed by the reading error of the log clock."""
        return self.days / (self.seconds - 1)

    def __str__(self) -> str:
        return (
            f"{self.days_per_second:.1f} days per second "
            f"({self.low:.1f} to {self.high:.1f}), {self.days} days in {self.seconds} s"
        )


def measure_speed(game: Game, days: int = 1825, *, timeout: float | None = None) -> Speed:
    """Advance ``days`` days and return the speed of the game.

    The game keeps the days it advanced. Raises ``SpeedError`` when less than
    20 s could be measured: ask for more days. Raises it too when ``debug.log`` is
    silent, before advancing if that was already known: launch the game again. Compare
    speeds only between runs made on the same computer, from the same date and with the
    same days, since the game slows down as a campaign grows.
    """
    if isinstance(days, bool) or not isinstance(days, int) or days <= 10:
        raise ValueError("days must be an integer above 10")
    if game._debug_log_is_silent():
        game._read_date(expected=game.date)  # debug.log shows this question if it came back
        if game._debug_log_is_silent():
            raise SpeedError(_SILENT)
    game.debug_log.read()
    start = len(game.debug_log.lines)
    game.advance(days, timeout=timeout)
    game.debug_log.read()
    if game.date is None:
        raise SpeedError("in-game date unknown after the advance")
    try:
        return speed_from_log(game.debug_log.lines[start:], days, game.date)
    except SpeedError as exc:
        if game._debug_log_is_silent():
            raise SpeedError(_SILENT) from exc
        raise


def speed_from_log(lines: Iterable[str], days: int, end: str) -> Speed:
    """Compute the speed of a ``tick_day <days>`` that ended on ``end`` from its log lines."""
    command = re.compile(rf"Running console command: tick_day {days}\s*$")
    last_day = dates.to_days(end)
    first_day = last_day - days
    started: int | None = None
    clock = 0
    reached: tuple[int, int] | None = None
    for line in lines:
        stamp = _CLOCK.match(line)
        if stamp is None:
            continue
        hours, minutes, seconds = (int(part) for part in stamp.groups())
        now = hours * 3600 + minutes * 60 + seconds
        if command.search(line):
            started = clock = now
            reached = None
            continue
        if started is None:
            continue
        # The log has no day: a clock that goes far back has passed midnight.
        later = (now - clock) % _DAY_SECONDS
        if later < _DAY_SECONDS // 2:
            clock += later
        found = _DATE.search(line)
        if found:
            day = dates.to_days(found.group(1))
            if first_day < day < last_day:
                reached = (day - first_day, clock - started)
    if started is None:
        raise SpeedError(f"no line for tick_day {days} in debug.log")
    if reached is None:
        raise SpeedError(
            f"{days} days passed before a date could be read on the way: ask for more days"
        )
    passed, elapsed = reached
    if elapsed < MIN_SECONDS:
        enough = math.ceil(days * 1.5 * MIN_SECONDS / max(elapsed, 1) / 100) * 100
        raise SpeedError(
            f"only {elapsed} s could be measured, at least {MIN_SECONDS} are needed: "
            f"ask for about {enough} days"
        )
    return Speed(days=passed, seconds=elapsed)


__all__ = ["MIN_SECONDS", "Speed", "SpeedError", "measure_speed", "speed_from_log"]
