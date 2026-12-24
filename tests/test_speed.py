"""Tests for the game speed measure (invented log lines, no CK3)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from puppetking import dates
from puppetking.speed import Speed, SpeedError, measure_speed, speed_from_log

START = "1066.9.15"


def _line(second: int, text: str) -> str:
    second %= 86_400
    clock = f"{second // 3600:02d}:{second // 60 % 60:02d}:{second % 60:02d}"
    return f"[{clock}][D][effectimpl.cpp:973]: {text}"


def _log(days: int, speed: float, *, at: int = 3600, every: int = 7) -> list[str]:
    """Lines written by an advance at a constant speed, with a probe every few seconds."""
    lines = [_line(at, f"Running console command: tick_day {days}")]
    second = 0
    passed = 0
    while passed < days:
        second += every
        passed = min(days, int(speed * second))
        lines.append(_line(at + second, "Running console command: effect debug_log_date = yes"))
        lines.append(_line(at + second, f"DATE: yes - {dates.add_days(START, passed)}"))
    return lines


def test_speed_ends_at_the_last_date_read_on_the_way() -> None:
    result = speed_from_log(_log(1825, 50), 1825, dates.add_days(START, 1825))
    assert result == Speed(days=1750, seconds=35)
    assert result.days_per_second == 50
    assert result.low < 50 < result.high
    assert str(result) == "50.0 days per second (48.6 to 51.5), 1750 days in 35 s"


def test_midnight_does_not_break_the_measure() -> None:
    lines = _log(1825, 50, at=86_390)
    assert speed_from_log(lines, 1825, dates.add_days(START, 1825)).seconds == 35


def test_lines_of_an_earlier_advance_are_ignored() -> None:
    lines = [*_log(1825, 10, at=100), *_log(1825, 50)]
    assert speed_from_log(lines, 1825, dates.add_days(START, 1825)).seconds == 35


def test_a_line_written_slightly_out_of_order_does_not_add_a_day() -> None:
    lines = _log(1825, 50)
    lines.insert(4, _line(3600 + 13, "something else"))
    assert speed_from_log(lines, 1825, dates.add_days(START, 1825)).seconds == 35


def test_lines_without_a_clock_are_ignored() -> None:
    lines = _log(1825, 50)
    lines[1:1] = ["", "  DATE: yes - 1070.1.1"]
    assert speed_from_log(lines, 1825, dates.add_days(START, 1825)).seconds == 35


def test_a_short_measure_is_refused_with_a_number_of_days() -> None:
    with pytest.raises(SpeedError, match=r"only 14 s .* about 1700 days"):
        speed_from_log(_log(750, 50), 750, dates.add_days(START, 750))


def test_an_advance_that_ends_before_the_first_date_is_refused() -> None:
    with pytest.raises(SpeedError, match="ask for more days"):
        speed_from_log(_log(300, 50), 300, dates.add_days(START, 300))


def test_a_log_without_the_command_is_refused() -> None:
    with pytest.raises(SpeedError, match="no line for tick_day"):
        speed_from_log(_log(1825, 50)[1:], 1825, dates.add_days(START, 1825))


def _game(lines: list[str], date: str | None) -> SimpleNamespace:
    log = SimpleNamespace(lines=_log(1825, 5), read=lambda: None)
    calls: list[tuple[int, float | None]] = []

    def advance(days: int, timeout: float | None = None) -> None:
        calls.append((days, timeout))
        log.lines.extend(lines)

    game = SimpleNamespace(
        debug_log=log, date=date, advance=advance, calls=calls, silent=False, asked=[]
    )
    game._debug_log_is_silent = lambda: game.silent
    game._read_date = lambda expected: game.asked.append(expected)
    return game


def test_measure_speed_reads_only_its_own_advance() -> None:
    game = _game(_log(1825, 50), dates.add_days(START, 1825))
    assert measure_speed(game, timeout=900).days_per_second == 50
    assert game.calls == [(1825, 900)]


def test_measure_speed_needs_the_date() -> None:
    with pytest.raises(SpeedError, match="date unknown"):
        measure_speed(_game([], None))


@pytest.mark.parametrize("days", [10, 0, -5, True, 100.0])
def test_measure_speed_refuses_short_advances_at_once(days) -> None:
    game = _game([], START)
    with pytest.raises(ValueError, match="above 10"):
        measure_speed(game, days)
    assert game.calls == []


def _go_silent(game: SimpleNamespace) -> None:
    advance = game.advance

    def silenced(days: int, timeout: float | None = None) -> None:
        advance(days, timeout)
        game.silent = True

    game.advance = silenced


@pytest.mark.parametrize("kept", [0, 1, 5])
def test_a_log_that_goes_silent_is_named(kept) -> None:
    # Nothing, the command alone, then the command and dates read during less than 20 s.
    game = _game(_log(1825, 50)[:kept], dates.add_days(START, 1825))
    _go_silent(game)
    with pytest.raises(SpeedError, match="debug.log is silent; launch the game again"):
        measure_speed(game)


def test_dates_read_before_the_silence_are_enough() -> None:
    game = _game(_log(1825, 50)[:9], dates.add_days(START, 1825))
    _go_silent(game)
    assert measure_speed(game) == Speed(days=1400, seconds=28)


def test_a_known_silence_is_named_before_advancing() -> None:
    game = _game(_log(1825, 50), START)
    game.silent = True
    with pytest.raises(SpeedError, match="debug.log is silent"):
        measure_speed(game)
    assert game.calls == [] and game.asked == [START]


def test_a_log_that_comes_back_is_measured() -> None:
    game = _game(_log(1825, 50), dates.add_days(START, 1825))
    game.silent = True

    def read_date(expected: str) -> None:
        game.silent = False

    game._read_date = read_date
    assert measure_speed(game).days_per_second == 50
