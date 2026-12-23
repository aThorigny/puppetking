"""Date and reload checks through ``error.log`` when ``debug.log`` has gone silent.

``_Ck3`` stands for the game. It really evaluates the effect files written by Puppet King,
so a question that is wrong, or ignored by the game, gives a wrong or a missing answer here.
"""

from __future__ import annotations

import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from puppetking import dates, trace
from puppetking import game as game_mod
from puppetking.debug_log import DebugLog
from puppetking.error_log_probe import (
    FILE_PREFIX,
    MARK,
    DateRange,
    ErrorLog,
    ladder,
    range_lines,
)
from puppetking.game import Game, PilotError
from puppetking.guardian import Guardian

_STAMP = "[18:22:07]"
_ERROR = f"{_STAMP}[E][trade_commands.cpp:437]: Trying to edit an invalid trade route\n"
_EFFECT_RE = re.compile(
    r"(?P<kind>if|else) = \{ (?:limit = \{ (?P<limit>.*) \} )?error_log = \"(?P<text>.*)\" \}"
)


class _Process:
    pid = 1234

    def poll(self):
        return None


class _Ck3:
    """A game with a date, global variables, two logs and a console."""

    def __init__(self, tmp_path: Path) -> None:
        self.user_dir = tmp_path / "ck3"
        self.logs = self.user_dir / "logs"
        self.logs.mkdir(parents=True)
        self.debug = self.logs / "debug.log"
        self.error = self.logs / "error.log"
        self.debug.write_text("", encoding="utf-8")
        self.error.write_text(_ERROR, encoding="utf-8")
        self.history = self.user_dir / "console_history.txt"
        self.history.write_text("observe\n", encoding="utf-8")
        self.mtime = self.history.stat().st_mtime_ns
        self.date = "1066.9.15"
        self.variables: set[str] = set()
        self.typed: list[str] = []
        self.files: list[str] = []  # effect files that were run
        self.silent = True  # no normal line in debug.log
        self.mute = False  # nothing in error.log either
        self.loading = False
        self.ignored: str | None = None  # trigger that the game does not understand
        self.before_command = lambda command: None
        self._buffer = ""

    # --- console (stands for keys.WindowMessages) ---
    def text(self, text: str) -> None:
        self._buffer += text

    def key(self, scancode: int) -> None:
        if scancode == game_mod.keys.SC_ENTER:
            command, self._buffer = self._buffer, ""
            self.command(command)

    def command(self, command: str) -> None:
        self.before_command(command)
        self.typed.append(command)
        with self.history.open("a", encoding="utf-8") as file:
            file.write(command + "\n")
        self.mtime += 1_000_000_000
        os.utime(self.history, ns=(self.mtime, self.mtime))
        self.log_normal(f"[D][console.cpp:94]: Running console command: {command}")
        if command in game_mod._DATE_PROBES:
            self.log_normal(f"[D][effectimpl.cpp:973]: DATE: yes - {self.date}")
        elif command.startswith("run "):
            self.run_file(self.user_dir / "run" / command.removeprefix("run "))

    # --- logs ---
    def log_normal(self, text: str) -> None:
        if not self.silent:
            with self.debug.open("a", encoding="utf-8") as file:
                file.write(f"{_STAMP}{text}\n")

    def log_error(self, text: str) -> None:
        for path in (self.error, self.debug):  # the game copies errors to debug.log
            with path.open("a", encoding="utf-8") as file:
                file.write(f"{_STAMP}[E]{text}\n")

    # --- effects ---
    def _is_true(self, limit: str) -> bool:
        pattern = r"(NOT = \{ )?(\w+) >?= ([\w.]+)"
        left = re.sub(pattern, "", limit)
        assert not re.search(r"\w", left), f"not understood: {left}"
        result = True
        for negated, trigger, value in re.findall(pattern, limit):
            if trigger == self.ignored:
                continue
            if trigger == "current_date":
                answer = dates.to_days(self.date) >= dates.to_days(value)
            else:
                assert trigger == "has_global_variable", trigger
                answer = value in self.variables
            result = result and answer != bool(negated)
        return result

    def run_file(self, path: Path) -> None:
        self.files.append(path.name)
        if self.mute:
            return
        raw = path.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        taken = False
        for number, line in enumerate(raw.decode("utf-8-sig").splitlines(), start=1):
            prefix = f"[jomini_effect_impl.cpp:444]: file: run/{path.name} line: {number}: "
            if not line or line.startswith("#"):
                continue
            if match := re.fullmatch(r'error_log = "(.*)"', line):
                self.log_error(prefix + match[1])
            elif match := re.fullmatch(r"set_global_variable = \{ name = (\w+) value = 1 \}", line):
                self.variables.add(match[1])
            elif match := re.fullmatch(r"remove_global_variable = (\w+)", line):
                self.variables.discard(match[1])
            else:
                match = _EFFECT_RE.fullmatch(line)
                assert match, f"not understood: {line}"
                taken = self._is_true(match["limit"]) if match["kind"] == "if" else not taken
                if taken:
                    self.log_error(prefix + match["text"])


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(time, "sleep", lambda s: now.__setitem__(0, now[0] + max(s, 0.0)))
    return now


@pytest.fixture
def ck3(tmp_path, clock):
    return _Ck3(tmp_path)


@pytest.fixture
def game(ck3, tmp_path):
    error_log = ErrorLog(ck3.error)
    error_log.skip_existing()
    game = Game(
        _Process(),
        DebugLog(ck3.debug),
        Guardian(ck3.user_dir, tmp_path / "backups"),
        tmp_path / "out",
        "1066.9.15",
        error_log=error_log,
    )
    game._keys = ck3
    game.save_name, game.save_date = "pk_lab", "1066.9.15"
    return game


def _moves(ck3, *steps):
    """Set the date to the next of ``steps`` before each probe (the last one stays)."""
    left = list(steps)

    def before(command: str) -> None:
        if not command.startswith("tick_day") and left:
            ck3.date = left.pop(0) if len(left) > 1 else left[0]

    ck3.before_command = before


def _pilot_log(game) -> str:
    return (game.output / "pilot_log.txt").read_text(encoding="utf-8")


# --- advance ---


def test_advance_goes_on_when_debug_log_goes_silent(ck3, game, clock):
    seen = []

    def before(command: str) -> None:
        if command in game_mod._DATE_PROBES:
            seen.append(command)
            ck3.silent = len(seen) > 1
            ck3.date = "1067.9.3" if len(seen) == 1 else "1067.9.10"

    ck3.silent = False
    ck3.before_command = before
    game.advance(360)

    assert game.date == "1067.9.10"
    assert clock[0] - 1000 < 60
    assert len(ck3.files) == 1
    assert "debug.log is silent: reading the date from error.log" in _pilot_log(game)
    assert game.errors() == []  # the probe is not an error of the mod
    assert not (ck3.user_dir / "run").exists()


def test_next_advance_does_not_wait_for_debug_log_again(ck3, game, clock):
    _moves(ck3, "1066.10.15")
    game.advance(30)
    started = clock[0]
    _moves(ck3, "1066.11.14")
    game.advance(30)
    assert game.date == "1066.11.14"
    assert clock[0] - started < 10


def test_debug_log_is_used_again_when_it_comes_back(ck3, game):
    _moves(ck3, "1066.10.15")
    game.advance(30)
    ck3.silent = False
    _moves(ck3, "1066.11.14")
    game.advance(30)
    files = len(ck3.files)
    _moves(ck3, "1066.12.14")
    game.advance(30)
    assert "debug.log is written again" in _pilot_log(game)
    assert game.date == "1066.12.14"
    assert len(ck3.files) == files


def test_errors_copied_to_debug_log_do_not_count_as_normal_lines(ck3, game):
    _moves(ck3, "1066.10.15")
    game.advance(30)
    ck3.log_error("[trade_commands.cpp:437]: Trying to edit an invalid trade route")
    assert game._debug_log_is_silent()


def test_both_logs_silent_still_fails_fast(ck3, game, clock):
    ck3.mute = True
    with pytest.raises(PilotError, match="error.log gave no answer either"):
        game.advance(365, timeout=900)
    assert 90 <= clock[0] - 1000 < 110
    assert game.date is None


def test_a_game_that_stands_still_is_not_taken_for_a_moving_one(ck3, game, clock):
    ck3.date = "1066.12.1"  # moved once, then blocked, in a wide range of the first probe
    ck3.before_command = lambda command: command.startswith("run ") and time.sleep(40)
    with pytest.raises(PilotError, match=r"date stayed at 1066\.12\.1 for .* event window"):
        game.advance(3650, timeout=3000)
    # The second probe only makes the first answer more exact: the 90 s keep running.
    assert len(ck3.files) == 4
    assert game.date is None


def test_a_slow_advance_is_seen_moving(ck3, game, clock):
    days = [0]

    def before(command: str) -> None:
        if command.startswith("run "):
            clock[0] += 20
            days[0] += 1
            ck3.date = dates.add_days("1066.9.15", days[0])

    ck3.before_command = before
    game.advance(12, timeout=900)
    assert game.date == "1066.9.27"
    assert clock[0] - 1000 > 200


def test_date_past_the_target_is_read_exactly(ck3, game):
    ck3.date = "1066.12.25"
    game.advance(30)
    assert game.date == "1066.12.25"


def test_unknown_start_date(ck3, game):
    game.date = None
    ck3.before_command = lambda command: command.startswith("tick_day") and setattr(
        ck3, "date", "1066.10.15"
    )
    game.advance(30)
    assert game.date == "1066.10.15"


def test_wait_until_reads_the_date_after_short_steps(ck3, game):
    ck3.before_command = lambda command: command.startswith("tick_day") and setattr(
        ck3, "date", dates.add_days(ck3.date, int(command.split()[1]))
    )
    assert game.wait_until(lambda: game.date == "1066.9.25", max_days=20, step_days=5) == 10


# --- answers that cannot be trusted ---


def test_trigger_ignored_by_the_game_is_refused(ck3, game):
    ck3.ignored = "current_date"  # every range then answers
    with pytest.raises(PilotError, match="expected one answer"):
        game.advance(30)
    assert game.date is None


def test_script_error_about_the_probe_is_refused(ck3, game):
    def before(command: str) -> None:
        if command.startswith("run "):
            ck3.log_error(f"[x.cpp:1]: Unknown trigger, file: {command.replace(' ', '/')}")

    ck3.before_command = before
    with pytest.raises(PilotError, match="reported an error in a date probe"):
        game.advance(30)
    assert game.date is None


def test_a_file_of_the_player_in_run_is_kept(ck3, game):
    mine = ck3.user_dir / "run" / "mine.txt"
    mine.parent.mkdir()
    mine.write_text("add_gold = 1", encoding="utf-8")
    _moves(ck3, "1066.10.15")
    game.advance(30)
    assert [path.name for path in mine.parent.iterdir()] == ["mine.txt"]


@pytest.mark.parametrize("date", ["1.1.1", "867.1.1", "1066.12.31", "1453.2.28", "9999.12.31"])
def test_exact_finds_any_date(ck3, game, date):
    ck3.date = date
    assert str(game._error_probe.exact(30)) == date
    assert len(ck3.files) <= 3


@pytest.mark.parametrize("days", [0, 1, 11, 45, 360, 1500, 36500])
def test_ladder_isolates_the_target_and_the_next_days(days):
    low = dates.to_days("1066.9.15")
    steps = ladder(low, low + days)
    assert steps[0] == low
    assert steps[-2:] == [low + days, low + days + 1]
    assert steps == sorted(set(steps))
    assert len(steps) <= 165
    assert len(range_lines("ab", steps)) == len(steps) + 1


def test_date_range_text():
    day = dates.to_days("1066.9.15")
    assert str(DateRange(day, day)) == "1066.9.15"
    assert str(DateRange(day, day + 1)) == "1066.9.15 to 1066.9.16"


# --- error.log reader ---


def test_error_log_leaves_probe_entries_out(tmp_path):
    path = tmp_path / "error.log"
    path.write_text(_ERROR, encoding="utf-8")
    log = ErrorLog(path)
    assert log.read() == [_ERROR.strip()]

    def add(text: str) -> None:
        with path.open("a", encoding="utf-8") as file:
            file.write(text)

    add(f"{_STAMP}[E][a.cpp:1]: file: run/x line: 1: {MARK}|ab|range=1\n")
    assert log.read() == []
    add("  rest of the same entry\n")
    assert log.read() == []
    add(f"{_STAMP}[E][b.cpp:1]: Script system error!\n  Location: run/{FILE_PREFIX}ab.txt\n")
    add(f"{_STAMP}[E][c.cpp:1]: Script system error!\n  Error: from a mod\n")
    assert log.read() == [f"{_STAMP}[E][c.cpp:1]: Script system error!", "  Error: from a mod"]
    add("  more\n")
    assert log.read() == ["  more"]
    # The end of a script error is an empty line that comes out with the probe.
    add(f"\n{_STAMP}[E][a.cpp:1]: file: run/x line: 1: {MARK}|ab|range=1\n")
    assert log.read() == []
    assert len(log.lines) == 4


# --- reload ---


class _Screen:
    def find(self, text, image=None):
        return (1, 1)

    def capture(self):
        return "image"

    def positions(self, image=None):
        return [
            ("pk_lab", (0, 0, 10, 10)),
            ("Filename: pk_lab", (100, 0, 50, 10)),
            ("Load", (100, 20, 20, 10)),
        ]

    def wait_for_position(self, text, timeout=10.0, **_):
        return (500, 500)

    def read(self, image=None):
        return []


class _Mouse:
    policy = "autonomous"

    def __init__(self) -> None:
        self.on_load = lambda: None
        self.refused = False

    @contextmanager
    def borrow(self, reason, max_duration=3.0, *, park=None):
        if reason == "reload: click Load" and self.refused:
            raise PilotError("mouse loan refused")
        yield self
        if reason == "reload: click Load":
            self.on_load()

    def click(self, x, y):
        pass


@pytest.fixture
def silent_game(ck3, game, monkeypatch):
    """A game on 1067.9.10 whose debug.log is known to be silent."""
    monkeypatch.setattr(game_mod.mouse, "client_size", lambda hwnd: (1920, 1080))
    game.screen, game.mouse = _Screen(), _Mouse()
    ck3.date = "1067.9.10"
    game.advance(360)
    assert game.date == "1067.9.10"
    ck3.typed.clear()
    return game


def _load(ck3) -> None:
    ck3.date = "1066.9.15"
    ck3.variables.clear()


def test_reload_is_confirmed_with_a_silent_debug_log(ck3, silent_game, clock):
    started = clock[0]
    silent_game.mouse.on_load = lambda: _load(ck3)
    silent_game.reload()
    assert silent_game.date == "1066.9.15"
    assert clock[0] - started < 60
    assert silent_game.errors() == []


def test_reload_not_done_is_never_announced(ck3, silent_game):
    with pytest.raises(PilotError, match="load is not confirmed.*still holds"):
        silent_game.reload()
    assert silent_game.date is None
    assert ck3.variables == set()


def test_same_date_does_not_prove_a_reload(ck3, silent_game):
    ck3.date = "1066.9.15"  # the date of the save, although nothing was loaded
    with pytest.raises(PilotError, match="load is not confirmed"):
        silent_game.reload()
    assert silent_game.date is None


def test_reload_of_another_save_is_refused(ck3, silent_game):
    def load_other() -> None:
        _load(ck3)
        ck3.date = "1070.1.1"

    silent_game.mouse.on_load = load_other
    with pytest.raises(PilotError, match=r"in-game date 1070\.1\.1 != save date 1066\.9\.15"):
        silent_game.reload()
    assert silent_game.date is None


def test_reload_waits_while_the_game_is_still_loading(ck3, silent_game):
    tries = []

    def before(command: str) -> None:
        if ck3.loading:
            tries.append(command)
            ck3.mute = len(tries) < 3
            if not ck3.mute:
                _load(ck3)

    ck3.before_command = before
    silent_game.mouse.on_load = lambda: setattr(ck3, "loading", True)
    silent_game.reload()
    assert silent_game.date == "1066.9.15"
    assert len(tries) > 3


@pytest.mark.parametrize(("load_s", "quiet_s"), [(None, 30), (12, 30), (45, 45), (500, 60)])
def test_nothing_is_typed_while_the_save_should_still_be_loading(
    ck3, silent_game, clock, load_s, quiet_s
):
    if load_s is not None:
        silent_game._timings.append(SimpleNamespace(kind="load", seconds=load_s))
    clicked = []

    def on_load() -> None:
        _load(ck3)
        clicked.append(clock[0])
        ck3.before_command = lambda command: clicked.append(clock[0])

    silent_game.mouse.on_load = on_load
    silent_game.reload(timeout=120)
    assert quiet_s <= clicked[1] - clicked[0] < quiet_s + 3


def test_reload_refused_before_load_removes_the_mark(ck3, silent_game):
    silent_game.mouse.refused = True
    with pytest.raises(PilotError, match="refused"):
        silent_game.reload()
    assert ck3.variables == set()
    assert silent_game.date == "1067.9.10"


def test_mark_that_cannot_be_removed_keeps_the_first_error(ck3, silent_game):
    silent_game.mouse.refused = True
    ck3.before_command = lambda command: setattr(ck3, "mute", bool(ck3.variables))
    with pytest.raises(PilotError, match="refused"):
        silent_game.reload()
    assert "may still be in the game" in _pilot_log(silent_game)


def test_mark_ignored_by_the_game_stops_before_the_menu(ck3, silent_game):
    ck3.ignored = "has_global_variable"
    silent_game.mouse.on_load = lambda: pytest.fail("Load was clicked")
    with pytest.raises(PilotError, match="could not mark the running game"):
        silent_game.reload()


def test_date_after_a_reload_is_read_from_debug_log_once_it_is_back(ck3, silent_game):
    def on_load() -> None:
        _load(ck3)
        ck3.silent = False
        ck3.log_normal("[D][x.cpp:1]: Setting idler 'Load Save'")
        ck3.log_normal("[D][x.cpp:1]: Setting idler 'In Game'")

    silent_game.mouse.on_load = on_load
    silent_game.reload()
    assert silent_game.date == "1066.9.15"
    assert ck3.typed[-1] in game_mod._DATE_PROBES


# --- silence that starts during the reload ---


def _load_lines(ck3) -> None:
    ck3.log_normal("[D][x.cpp:1]: Setting idler 'Load Save'")
    ck3.log_normal("[D][x.cpp:1]: Setting idler 'In Game'")


@pytest.fixture
def talking_game(ck3, silent_game):
    """The same game, with a debug.log that works again and is known to."""
    ck3.silent = False
    silent_game._silent_from = None
    ck3.files.clear()
    return silent_game


def test_working_debug_log_confirms_a_reload(ck3, talking_game, clock):
    started = clock[0]

    def on_load() -> None:
        _load(ck3)
        _load_lines(ck3)

    talking_game.mouse.on_load = on_load
    talking_game.reload()
    assert talking_game.date == "1066.9.15"
    assert clock[0] - started < 15
    assert len(ck3.files) == 1  # the mark, and no question after the load
    assert talking_game._silent_from is None


def test_silence_during_a_reload_does_not_fail_it(ck3, talking_game, clock):
    clicked = []

    def on_load() -> None:
        ck3.silent = True
        _load(ck3)
        clicked.append(clock[0])
        ck3.before_command = lambda command: clicked.append(clock[0])

    talking_game.mouse.on_load = on_load
    talking_game.reload()
    assert talking_game.date == "1066.9.15"
    assert 30 <= clicked[1] - clicked[0] < 33  # nothing is typed before
    assert clock[0] - clicked[0] < 60
    talking_game.reload()  # and the silence is known from now on
    assert talking_game.date == "1066.9.15"


def test_silence_that_nothing_noticed_does_not_fail_a_reload(ck3, silent_game):
    silent_game._silent_from = None
    silent_game.mouse.on_load = lambda: _load(ck3)
    silent_game.reload()
    assert silent_game.date == "1066.9.15"


def test_silence_after_the_first_loading_line(ck3, talking_game, clock):
    clicked = []

    def on_load() -> None:
        ck3.log_normal("[D][x.cpp:1]: Setting idler 'Load Save'")
        ck3.silent = True
        _load(ck3)
        clicked.append(clock[0])
        ck3.before_command = lambda command: clicked.append(clock[0])

    talking_game.mouse.on_load = on_load
    talking_game.reload(timeout=120)
    assert talking_game.date == "1066.9.15"
    assert clicked[1] - clicked[0] >= 120  # the game said that it was loading: nothing is typed


@pytest.mark.parametrize("silent", [True, False])
def test_missed_click_is_never_announced(ck3, talking_game, silent):
    ck3.date = "1066.9.15"  # already the date of the save
    talking_game.mouse.on_load = lambda: setattr(ck3, "silent", silent)
    with pytest.raises(PilotError, match="load is not confirmed.*still holds"):
        talking_game.reload()
    assert talking_game.date is None


@pytest.mark.parametrize("silent_after", [True, False])
def test_load_lines_of_an_earlier_reload_do_not_count(ck3, talking_game, silent_after):
    ck3.date = "1066.9.15"

    def before(command: str) -> None:  # lines held back until the next command
        ck3.before_command = lambda command: None
        _load_lines(ck3)
        ck3.silent = silent_after

    ck3.before_command = before
    with pytest.raises(PilotError, match="load is not confirmed.*still holds"):
        talking_game.reload()


@pytest.mark.parametrize("loaded", [True, False])
def test_reload_without_a_mark_relies_on_debug_log(ck3, talking_game, loaded):
    ck3.mute = True

    def on_load() -> None:
        ck3.mute = False
        if loaded:
            _load(ck3)
            _load_lines(ck3)

    talking_game.mouse.on_load = on_load
    if loaded:
        talking_game.reload()
        assert talking_game.date == "1066.9.15"
    else:
        with pytest.raises(PilotError, match="no \"Setting idler 'Load Save'\" line"):
            talking_game.reload()
    assert "no check through error.log" in _pilot_log(talking_game)


def test_reports_know_the_mark_of_the_probe():
    assert f"{MARK}|" == trace._PROBE_MARK


def test_mark_is_no_longer_tried_after_two_failures(ck3, talking_game):
    ck3.mute = True

    def on_load() -> None:
        ck3.mute = False
        _load(ck3)
        _load_lines(ck3)

    talking_game.mouse.on_load = on_load
    for _ in range(2):
        ck3.mute = True
        talking_game.reload()
    ck3.files.clear()
    talking_game.reload()
    assert not ck3.files
    assert _pilot_log(talking_game).count("no check through error.log") == 2


@pytest.fixture
def later(clock, monkeypatch):
    """Call ``later(seconds, function)`` to have it run while the test sleeps."""
    events: list[tuple[float, object]] = []

    def sleep(seconds: float) -> None:
        end = clock[0] + max(seconds, 0)
        while due := [event for event in events if event[0] <= end]:
            event = min(due, key=lambda item: item[0])
            events.remove(event)
            clock[0] = max(clock[0], event[0])
            event[1]()
        clock[0] = end

    monkeypatch.setattr(time, "sleep", sleep)
    return lambda seconds, function: events.append((clock[0] + seconds, function))


@pytest.mark.parametrize(
    ("timeout", "first_s", "second_s"), [(120, 4, 110), (120, 40, 130), (20, 12, 30)]
)
def test_slow_load_is_waited_for_with_a_working_log(
    ck3, talking_game, clock, later, timeout, first_s, second_s
):
    clicked = []

    def on_load() -> None:
        clicked.append(clock[0])
        later(first_s, lambda: ck3.log_normal("[D][x.cpp:1]: Setting idler 'Load Save'"))
        later(second_s - 3, lambda: _load(ck3))
        later(second_s, lambda: ck3.log_normal("[D][x.cpp:1]: Setting idler 'In Game'"))

    talking_game.mouse.on_load = on_load
    talking_game.reload(timeout=timeout)
    assert talking_game.date == "1066.9.15"
    assert second_s <= clock[0] - clicked[0] < second_s + 15
    assert "checked through error.log" not in _pilot_log(talking_game)
    assert talking_game._silent_from is None


def test_mark_gone_is_not_enough_while_debug_log_is_written(ck3, talking_game):
    talking_game.mouse.on_load = lambda: _load(ck3)  # no loading line, although the log works
    with pytest.raises(PilotError, match="debug.log is written, but does not show it"):
        talking_game.reload()
    assert talking_game.date is None


def test_silence_after_the_first_line_of_a_load_that_never_ends(ck3, talking_game):
    ck3.date = "1066.9.15"

    def on_load() -> None:
        ck3.log_normal("[D][x.cpp:1]: Setting idler 'Load Save'")
        ck3.silent = True

    talking_game.mouse.on_load = on_load
    with pytest.raises(PilotError, match="'In Game'.*not confirmed.*still holds"):
        talking_game.reload()
    assert talking_game.date is None


@pytest.mark.parametrize("timeout", [10, 20, 120])
def test_missed_click_does_not_wait_forever_and_removes_the_mark(
    ck3, talking_game, clock, timeout
):
    started = clock[0]
    talking_game.mouse.on_load = lambda: setattr(ck3, "silent", True)
    with pytest.raises(PilotError, match="still holds"):
        talking_game.reload(timeout=timeout)
    assert clock[0] - started < timeout + 60
    assert ck3.variables == set()


def test_locked_error_log_does_not_fail_a_reload(ck3, talking_game, monkeypatch):
    def locked(timeout: float) -> str:
        raise PermissionError("error.log is locked")

    def on_load() -> None:
        _load(ck3)
        _load_lines(ck3)

    monkeypatch.setattr(talking_game._error_probe, "set_mark", locked)
    talking_game.mouse.on_load = on_load
    talking_game.reload()
    assert talking_game.date == "1066.9.15"


def test_failed_mark_does_not_let_older_lines_count(ck3, talking_game):
    ck3.date = "1066.9.15"
    ck3.mute = True

    def before(command: str) -> None:  # lines held back until this command
        ck3.before_command = lambda command: None
        _load_lines(ck3)

    ck3.before_command = before
    talking_game.mouse.on_load = lambda: setattr(ck3, "mute", False)
    with pytest.raises(PilotError, match="Load Save"):
        talking_game.reload()
    assert talking_game.date is None


def test_silence_that_starts_after_the_first_question(ck3, talking_game):
    asked = []

    def before(command: str) -> None:
        asked.append(command)
        if len(asked) == 2:  # the first question was answered, and shown in debug.log
            ck3.silent = True
            _load(ck3)

    talking_game.mouse.on_load = lambda: setattr(ck3, "before_command", before)
    talking_game.reload()
    assert talking_game.date == "1066.9.15"


def test_silence_without_a_mark_is_told_and_the_next_reload_works(ck3, silent_game):
    silent_game._silent_from = None
    ck3.mute = True

    def on_load() -> None:
        ck3.mute = False
        _load(ck3)

    silent_game.mouse.on_load = on_load
    with pytest.raises(PilotError, match=r"Load Save.*next reload\(\)"):
        silent_game.reload()
    assert silent_game.date is None
    silent_game.reload()
    assert silent_game.date == "1066.9.15"


def test_reload_refused_before_load_removes_the_mark_with_a_working_log(ck3, talking_game):
    talking_game.mouse.refused = True
    with pytest.raises(PilotError, match="refused"):
        talking_game.reload()
    assert ck3.variables == set()
    assert talking_game.date == "1067.9.10"


# --- lines that debug.log held back ---


def test_dates_held_back_by_debug_log_are_never_announced(ck3, silent_game):
    """The lines held back during a silence can come out after a reload, in several parts."""
    silent_game.mouse.on_load = lambda: _load(ck3)
    silent_game.reload()

    def before(command: str) -> None:
        if command.startswith("tick_day"):
            ck3.silent = False
            ck3.log_normal("[D][effectimpl.cpp:973]: DATE: yes - 1067.9.3")
            ck3.silent = True
        elif command in game_mod._DATE_PROBES:
            ck3.silent = False
            ck3.log_normal("[D][effectimpl.cpp:973]: DATE: yes - 1067.9.10")
        else:
            ck3.date = "1066.10.15"

    ck3.before_command = before
    silent_game.advance(30)
    assert silent_game.date == "1066.10.15"


def test_load_lines_held_back_by_debug_log_do_not_prove_a_reload(ck3, silent_game):
    ck3.date = "1066.9.15"  # already the date of the save

    def on_load() -> None:  # the click was lost; the lines are those of an earlier reload
        ck3.silent = False
        ck3.log_normal("[D][x.cpp:1]: Setting idler 'Load Save'")
        ck3.log_normal("[D][x.cpp:1]: Setting idler 'In Game'")

    silent_game.mouse.on_load = on_load
    with pytest.raises(PilotError, match="load is not confirmed.*still holds"):
        silent_game.reload()
    assert silent_game.date is None
