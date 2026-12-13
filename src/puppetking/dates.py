"""In-game date helpers for Crusader Kings III (``YYYY.M.D`` format).

Non-leap-year calendar (365 days per year). Month lengths verified in-game
(CK3 1.21.1.1): ``tick_day 30`` advances from ``1066.9.15`` to ``1066.10.15``,
and ``tick_day 78`` advances from ``1066.10.15`` to ``1067.1.1``
(``meta_date=1067.1.1`` in the save). The absence of leap years was also
measured (CK3 1.21.1.1): 530 days from ``1066.9.17``, counted with 28-day
Februaries, end on ``1068.3.1`` (see ``docs/measured-facts.md``). Every
``Game.save()`` still checks the actual ``meta_date`` written by the game.
"""

from __future__ import annotations

import re

DAYS_PER_MONTH = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_CUMULATIVE = [sum(DAYS_PER_MONTH[:i]) for i in range(12)]


def parse(date: str) -> tuple[int, int, int]:
    """Parse a CK3 date string ``'year.month.day'`` into ``(year, month, day)``."""
    match = re.fullmatch(r"\s*(\d+)\.(\d+)\.(\d+)\s*", date)
    if not match:
        raise ValueError(f"expected CK3 date (year.month.day): {date!r}")
    year, month, day = (int(x) for x in match.groups())
    if not (1 <= month <= 12 and 1 <= day <= DAYS_PER_MONTH[month - 1]):
        raise ValueError(f"invalid date: {date!r}")
    return year, month, day


def to_days(date: str) -> int:
    """Convert a CK3 date string to an absolute day index (365-day years)."""
    year, month, day = parse(date)
    return year * 365 + _CUMULATIVE[month - 1] + (day - 1)


def from_days(n: int) -> str:
    """Convert an absolute day index back to a CK3 date string."""
    year, rem = divmod(n, 365)
    month = 12
    while _CUMULATIVE[month - 1] > rem:
        month -= 1
    return f"{year}.{month}.{rem - _CUMULATIVE[month - 1] + 1}"


def days_between(start: str, end: str) -> int:
    """Return the signed number of days from ``start`` to ``end``."""
    return to_days(end) - to_days(start)


def add_days(date: str, days: int) -> str:
    """Return the CK3 date ``days`` after ``date``."""
    return from_days(to_days(date) + days)
