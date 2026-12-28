"""Tests for the queue of the programs that want the game: no game, and mostly no waiting."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from puppetking import game_queue, guardian
from puppetking.game_queue import (
    CALM_SECONDS,
    PLAYING,
    SILENT_SECONDS,
    WAITING,
    Entry,
    GameInUse,
    Stopped,
)
from puppetking.guardian import ProcessId

ME = os.getpid()
OTHER, THIRD, OTHER_GAME, PLAYER_GAME = 900001, 900002, 900003, 900004


class Computer:
    """Fake processes, a fake clock, and what happens while this program sleeps."""

    def __init__(self, monkeypatch) -> None:
        self.clock = 1_000_000.0
        self.alive = {ME: 1.0}
        self.games: set[int] = set()  # those that Windows lists
        self.later: list[tuple[float, Callable[[], None]]] = []
        self.said: list[str] = []
        start = self.alive.get
        monkeypatch.setattr(guardian, "_process_start", start)
        monkeypatch.setattr(game_queue, "_process_start", start)
        monkeypatch.setattr(game_queue, "_now", lambda: self.clock)
        monkeypatch.setattr(game_queue, "_clock", lambda: self.clock)
        monkeypatch.setattr(game_queue, "_sleep", self.sleep)
        monkeypatch.setattr(game_queue, "_held", None)
        monkeypatch.setattr(game_queue, "_stale", set())

    def sleep(self, seconds: float) -> None:
        self.clock += seconds
        due = [item for item in self.later if item[0] <= self.clock]
        self.later = [item for item in self.later if item[0] > self.clock]
        for _, action in due:
            action()

    def after(self, seconds: float, action: Callable[[], None]) -> None:
        self.later.append((self.clock + seconds, action))

    def add(self, what: str, pid: int, state: str = WAITING, **fields) -> int:
        """Add the line of another program."""
        self.alive.setdefault(pid, 5.0)
        with game_queue._changing() as change:
            entry = Entry(
                change.new_id(),
                state,
                what,
                self.clock,
                ProcessId(pid, self.alive[pid]),
                seen=self.clock,
                started=self.clock if state == PLAYING else None,
                **fields,
            )
            change.entries.append(entry)
        return entry.id

    def play(self, what: str, pid: int, game: int = OTHER_GAME, **fields) -> int:
        """Let another program play."""
        self.open(game)
        return self.add(what, pid, PLAYING, game=ProcessId(game, self.alive[game]), **fields)

    def open(self, game: int = PLAYER_GAME) -> None:
        self.alive[game] = 7.0
        self.games.add(game)

    def quit(self, game: int = PLAYER_GAME) -> None:
        self.alive.pop(game, None)
        self.games.discard(game)

    def kill(self, pid: int) -> None:
        self.alive.pop(pid)

    def finish(self, entry_id: int, game: int = OTHER_GAME) -> None:
        self.quit(game)
        self.leave(entry_id)

    def leave(self, entry_id: int) -> None:
        """Let another program remove its line."""
        with game_queue._changing() as change:
            change.remove(change.get(entry_id))

    def take(self, what: str = "mine", **options) -> game_queue.Turn:
        options.setdefault("say", self.said.append)
        return game_queue.take(
            what,
            is_game_running=lambda: bool(self.games),
            is_another_running=lambda pid: bool(self.games - {pid}),
            **options,
        )

    def lines(self) -> list[tuple[str, str]]:
        return [(entry.what, entry.state) for entry in game_queue.read().entries]


@pytest.fixture
def computer(monkeypatch) -> Computer:
    return Computer(monkeypatch)


def test_a_free_game_is_taken_at_once_and_given_back(computer):
    before = computer.clock
    turn = computer.take(wait=0)
    assert computer.clock == before and computer.said == []
    assert computer.lines() == [("mine", PLAYING)]
    turn.release()
    turn.release()
    assert computer.lines() == []


def test_programs_go_in_the_order_they_came(computer):
    first = computer.play("first", OTHER)
    second = computer.add("second", THIRD)
    order = []

    def second_plays() -> None:
        order.append("second")
        with game_queue._changing() as change:
            change.put(
                game_queue.replace(change.get(second), state=PLAYING, started=computer.clock)
            )

    computer.after(10, lambda: computer.finish(first))
    computer.after(20, second_plays)
    computer.after(40, lambda: computer.finish(second))
    computer.take()
    assert order == ["second"]
    assert computer.lines() == [("mine", PLAYING)]
    assert "in use by first" in computer.said[1] and "2 to go before you" in computer.said[1]
    assert any("kept for second" in line for line in computer.said)
    assert computer.said[-1] == "The game is free: going on."


def test_giving_up_leaves_the_queue_and_says_who_has_the_game(computer):
    computer.play("their series", OTHER, expected=600.0)
    with pytest.raises(GameInUse) as caught:
        computer.take(wait=0)
    assert "in use by their series for 0 s, about 10 min left" in str(caught.value)
    assert computer.said == []  # nobody waited
    with pytest.raises(GameInUse):
        computer.take(wait=30)
    assert computer.lines() == [("their series", PLAYING)]


@pytest.mark.parametrize("error", [KeyboardInterrupt, Stopped])
def test_a_stopped_wait_leaves_the_queue(computer, error):
    computer.play("their series", OTHER)
    options = {}
    if error is Stopped:
        options["stop"] = lambda: computer.clock > 1_000_010
    else:

        def ctrl_c() -> None:
            raise KeyboardInterrupt

        computer.after(5, ctrl_c)
    with pytest.raises(error):
        computer.take(**options)
    assert computer.lines() == [("their series", PLAYING)]


def test_a_killed_program_that_waited_is_forgotten(computer):
    computer.add("killed", OTHER)
    computer.kill(OTHER)
    computer.take(wait=0)
    assert computer.lines() == [("mine", PLAYING)]


def test_a_process_number_used_again_is_another_program(computer):
    computer.play("killed", OTHER)
    computer.alive[OTHER] = 6.0
    computer.quit(OTHER_GAME)
    computer.take(wait=0)


def test_the_game_of_a_killed_program_is_waited_for(computer):
    computer.play("killed", OTHER)
    computer.after(3, lambda: computer.kill(OTHER))
    computer.after(60, lambda: computer.quit(OTHER_GAME))
    before = computer.clock
    computer.take()
    told = [line for line in computer.said if "which was stopped" in line]
    assert len(told) == 1 and "Quit the game to let the next program go on" in told[0]
    assert computer.clock - before < 60 + CALM_SECONDS  # it was not the player's game


def test_a_silent_program_is_passed_but_keeps_its_place(computer):
    computer.add("frozen", OTHER)
    before = computer.clock
    turn = computer.take()
    assert SILENT_SECONDS < computer.clock - before < SILENT_SECONDS + 10
    assert computer.lines() == [("frozen", WAITING), ("mine", PLAYING)]
    turn.release()


def test_a_waiting_program_gives_signs_of_life(computer):
    first = computer.play("first", OTHER)
    seen = []
    computer.after(300, lambda: seen.append(game_queue.read().waiting[0].seen))
    computer.after(301, lambda: computer.finish(first))
    computer.take()
    assert computer.clock - seen[0] < SILENT_SECONDS


def test_the_game_of_the_player_is_never_rushed(computer):
    computer.open()
    computer.after(600, computer.quit)
    computer.after(660, computer.open)  # they start it again
    computer.after(900, computer.quit)
    before = computer.clock
    computer.take()
    assert computer.clock - before >= 900 + CALM_SECONDS
    assert "probably by the player" in computer.said[1]
    assert sum("in case you start it again" in line for line in computer.said) == 2


def test_the_last_game_of_the_queue_is_not_taken_for_the_player(computer):
    entry = computer.play("first", OTHER)

    def finish() -> None:
        computer.leave(entry)  # Windows still lists its game

    computer.after(10, finish)
    computer.after(20, lambda: computer.quit(OTHER_GAME))
    before = computer.clock
    computer.take()
    assert computer.clock - before < 30


def test_the_same_news_is_told_again_from_time_to_time(computer):
    computer.play("first", OTHER)
    with pytest.raises(GameInUse):
        computer.take(wait=16 * 60)
    assert sum("in use by first" in line for line in computer.said) == 4


def test_files_still_being_put_back_are_waited_for(computer):
    left = ["closed, but not ready"] * 3
    computer.take(not_ready=lambda: left.pop() if left else None)
    assert "Crusader Kings III is closed, but not ready." in computer.said


def test_a_game_that_makes_wait_is_never_said_to_be_free(computer):
    computer.open()
    computer.after(60, computer.quit)
    left = ["closed, but not ready"] * 3
    news = []
    computer.take(not_ready=lambda: left.pop() if left else None, on_news=news.append)
    told = {}
    for item in news:
        data = item.to_dict()
        assert data["free"] is False
        told.setdefault(item.kind[0], []).append(data["seconds_to_wait"])
    assert set(told["open"]) == set(told["files"]) == {None}
    assert told["calm"][0] == CALM_SECONDS and 0 < told["calm"][-1] < 10


def test_a_launch_that_would_be_refused_does_not_wait(computer):
    computer.play("first", OTHER)
    calls = []

    def refuse() -> None:
        calls.append(computer.clock)
        raise ValueError("no such save")

    with pytest.raises(ValueError, match="no such save"):
        computer.take(before_waiting=refuse)
    assert calls == [1_000_000.0]
    assert computer.lines() == [("first", PLAYING)]


def test_a_turn_is_shared_inside_one_process(computer):
    outer = computer.take("outer")
    inner = computer.take("inner")
    outer.release()
    assert computer.lines() == [("outer", PLAYING)]
    inner.release()
    assert computer.lines() == []


def test_give_up_turn_ends_every_use(computer):
    turn = computer.take()
    computer.take()
    game_queue.give_up_turn()
    assert computer.lines() == []
    newer = computer.take()
    turn.release()  # an old one changes nothing
    assert computer.lines() == [("mine", PLAYING)]
    newer.release()


def test_the_time_spent_waiting_is_counted(computer):
    entry = computer.play("first", OTHER)
    computer.after(100, lambda: computer.finish(entry))
    before = game_queue.waited()
    computer.take()
    assert game_queue.waited() - before == pytest.approx(100, abs=3)


def test_the_player_reserves_and_goes_first(computer):
    playing = computer.play("first", OTHER)
    computer.add("second", THIRD)
    entry = game_queue.reserve(3600)
    assert computer.lines()[0] == ("the player", "reserved")
    assert game_queue.reserve(1800).until < entry.until  # it replaces the first one
    assert len(game_queue.read().entries) == 3
    computer.finish(playing)
    computer.kill(THIRD)
    before = computer.clock
    computer.take()
    assert computer.clock - before == pytest.approx(1800, abs=5)
    assert any("reserved for the player until" in line for line in computer.said)


def test_release_ends_the_reservation(computer):
    assert not game_queue.release_reservation()
    game_queue.reserve()
    computer.after(30, game_queue.release_reservation)
    before = computer.clock
    computer.take()
    assert computer.clock - before < 40


@pytest.mark.parametrize("seconds", [0, -1, float("nan"), 25 * 3600])
def test_a_reservation_has_a_limit(computer, seconds):
    with pytest.raises(ValueError, match="24 hours"):
        game_queue.reserve(seconds)


def test_a_program_can_be_moved_before_a_reservation(computer):
    game_queue.reserve()
    computer.add("other", OTHER)
    computer.after(10, lambda: game_queue.move_first(3))
    before = computer.clock
    computer.take()
    assert computer.clock - before < 20
    assert game_queue.move_first(99) is None
    assert game_queue.move_first(3) is None  # it plays


def test_the_queue_for_a_program_or_an_agent(computer):
    computer.play("their series", OTHER, expected=600.0)
    computer.add("next one", THIRD, expected=60.0)
    computer.clock += 100
    data = game_queue.read().to_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["free"] is False and data["ahead_of_you"] == 1  # the second one is silent
    assert data["playing"] == {
        "id": 1,
        "what": "their series",
        "seconds": 100,
        "seconds_left": 500,
        "left_by_a_stopped_program": False,
    }
    assert data["seconds_to_wait"] == 500
    hidden = json.dumps(game_queue.read().to_dict(names=False))
    assert "their series" not in hidden and "next one" not in hidden


def test_time_to_wait_is_not_invented(computer):
    computer.play("first", OTHER)
    assert game_queue.read().to_dict()["seconds_to_wait"] is None
    computer.finish(1)
    computer.play("second", OTHER, expected=600.0, at_least=True)
    queue = game_queue.read()
    assert queue.to_dict()["seconds_to_wait"] is None
    assert "at least 10 min left" in game_queue.describe(queue.playing)
    computer.clock += 1000
    assert "time left not known" in game_queue.describe(queue.playing)


def test_read_sees_the_game_of_the_player(computer):
    def look() -> bool:
        return game_queue.read(
            lambda: bool(computer.games), lambda pid: bool(computer.games - {pid})
        ).to_dict()["opened_by_the_player"]

    assert look() is False
    computer.open()
    assert look() is True
    computer.quit()
    entry = computer.play("first", OTHER)
    assert look() is False
    computer.leave(entry)
    assert look() is False  # Windows still lists the game that was just closed
    computer.clock += 61
    assert look() is True


@pytest.mark.parametrize(
    "text",
    ["", "{", "[]", '{"v": 0}', '{"v": 1, "closed": null, "entries": [{"id": 1}]}', "[" * 100_000],
)
def test_a_damaged_file_counts_as_empty(computer, text):
    game_queue.path().parent.mkdir(parents=True, exist_ok=True)
    game_queue.path().write_text(text, encoding="utf-8")
    computer.take(wait=0)
    assert computer.lines() == [("mine", PLAYING)]


def test_the_file_of_a_later_version_is_left_alone(computer):
    game_queue.path().parent.mkdir(parents=True, exist_ok=True)
    game_queue.path().write_text('{"v": 2}', encoding="utf-8")
    computer.take(wait=0).release()
    assert game_queue.path().read_text(encoding="utf-8") == '{"v": 2}'
    computer.open()
    with pytest.raises(GameInUse, match="already running"):
        computer.take(wait=0)


def test_a_line_with_the_same_number_can_be_another_program(computer):
    turn = computer.take()
    game_queue.path().unlink()
    computer.add("other", OTHER, PLAYING)  # it also has the number 1
    game_queue.game_started(PLAYER_GAME)
    turn.release()
    assert computer.lines() == [("other", PLAYING)]
    assert game_queue.read().playing.game is None


def test_a_line_that_could_not_be_removed_does_not_block_this_program(computer, monkeypatch):
    turn = computer.take()
    with monkeypatch.context() as patch:

        def refuse(*args):
            raise PermissionError("in use")

        patch.setattr(game_queue, "_store", refuse)
        turn.release()
    assert computer.lines() == []
    computer.take("again", wait=0).release()
    computer.take("and again", wait=0)
    assert computer.lines() == [("and again", PLAYING)]


def test_a_lock_held_for_a_moment_does_not_cost_the_place(computer, monkeypatch):
    computer.play("first", OTHER)
    computer.after(30, lambda: computer.finish(1))
    add, tries = game_queue._add, []

    def busy_once(*args):
        tries.append(args)
        if len(tries) == 1:
            raise game_queue.LockBusy({})
        return add(*args)

    monkeypatch.setattr(game_queue, "_add", busy_once)
    computer.take()
    assert computer.lines() == [("mine", PLAYING)]


def test_a_program_that_cannot_write_respects_the_turn_of_the_others(computer, monkeypatch):
    computer.add("first", OTHER, PLAYING)  # its game is not open yet

    def refuse(*args):
        raise PermissionError("read only")

    monkeypatch.setattr(game_queue, "_add", refuse)
    with pytest.raises(GameInUse, match="in use by first"):
        computer.take(wait=0)


def test_a_sleeping_computer_changes_neither_the_wait_nor_the_order(computer):
    playing = computer.play("first", OTHER)
    second = computer.add("second", THIRD)

    def sleep_all_night() -> None:
        computer.clock += 8 * 3600
        computer.finish(playing)

    def second_wakes_up() -> None:
        with game_queue._changing() as change:
            change.put(game_queue.replace(change.get(second), seen=computer.clock))

    computer.after(10, sleep_all_night)
    computer.after(8 * 3600 + 1, second_wakes_up)
    computer.after(8 * 3600 + 30, lambda: computer.finish(second))
    before = computer.clock
    computer.take(wait=600)
    assert computer.clock - before >= 8 * 3600 + 30


def test_a_clock_set_back_does_not_freeze_the_queue(computer):
    game_queue.reserve()
    computer.add("frozen", OTHER)
    computer.clock -= 30 * 24 * 3600
    before = computer.clock
    computer.take()
    assert computer.clock - before < 10


def test_the_names_stay_hidden_when_the_reason_is_told_later(computer):
    computer.add("secret_script.py", OTHER)
    news = []
    with pytest.raises(GameInUse):
        computer.take(wait=0, on_news=news.append)
    computer.clock += SILENT_SECONDS + 1
    assert "secret" in news[0].message()
    assert "secret" not in news[0].message(names=False) + news[0].reason


def test_a_deleted_file_puts_the_program_back_in_line(computer):
    computer.open()
    computer.after(10, lambda: game_queue.path().unlink())
    computer.after(20, computer.quit)
    computer.take()
    assert computer.lines() == [("mine", PLAYING)]


def test_without_a_file_the_running_game_is_still_looked_for(computer, monkeypatch, tmp_path):
    blocked = tmp_path / "a file"
    blocked.write_text("", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(blocked))
    computer.take(wait=0).release()
    computer.open()
    with pytest.raises(GameInUse, match="already running"):
        computer.take(wait=0)


def test_a_first_answer_that_windows_refuses_is_an_error(computer):
    def unknown() -> bool:
        raise RuntimeError("cannot tell")

    with pytest.raises(RuntimeError, match="cannot tell"):
        game_queue.take("mine", is_game_running=unknown, is_another_running=lambda pid: True)
    assert computer.lines() == []


@pytest.mark.parametrize("wait", [-1, float("nan")])
def test_the_wait_must_make_sense(computer, wait):
    with pytest.raises(ValueError, match="wait must be 0 or more"):
        computer.take(wait=wait)


@pytest.mark.parametrize(
    ("arguments", "name"),
    [
        (["C:/x/puppetking/__main__.py", "run", "a.toml"], "puppetking run"),
        (["C:/x/Scripts/pytest.exe", "-q"], "pytest"),
        (["C:/x/pytest/__main__.py", "C:/Users/Jane/tests"], "pytest"),
        (["my_script.py"], "my_script.py"),
        (["-c"], "a Python program"),
        ([], "a Python program"),
    ],
)
def test_program_name(monkeypatch, arguments, name):
    monkeypatch.setattr(sys, "argv", arguments)
    assert game_queue.program_name() == name


_PROGRAM = """
import sys, time
from pathlib import Path
from puppetking import game_queue
game_queue.POLL_SECONDS = 0.05
name, log, hold = sys.argv[1], Path(sys.argv[2]), float(sys.argv[3])
def note(what):
    with log.open("a") as out:
        out.write(f"{name} {what}\\n")
with game_queue.take(name, is_game_running=lambda: False,
                     is_another_running=lambda pid: False, say=lambda line: None):
    note("in")
    time.sleep(hold)
    note("out")
"""


def test_real_programs_never_play_together(tmp_path):
    log = tmp_path / "log.txt"
    source = str(Path(game_queue.__file__).parents[1])
    env = {**os.environ, "PYTHONPATH": source}

    def start(name: str, hold: float) -> subprocess.Popen:
        return subprocess.Popen(  # noqa: S603  fixed argument list, no shell
            [sys.executable, "-c", _PROGRAM, name, str(log), str(hold)], env=env
        )

    killed = start("killed", 60)
    try:
        while not log.exists() or "killed in" not in log.read_text(encoding="utf-8"):
            assert killed.poll() is None
            game_queue.time.sleep(0.02)
        others = [start(name, 0.2) for name in ("a", "b", "c", "d")]
        while len(game_queue.read().waiting) < 4:
            assert all(other.poll() is None for other in others)
            game_queue.time.sleep(0.02)
        order = [entry.what for entry in game_queue.read().waiting]
    finally:
        killed.kill()
        killed.wait()
    assert [other.wait(30) for other in others] == [0] * 4
    expected = ["killed in"] + [f"{name} {what}" for name in order for what in ("in", "out")]
    assert log.read_text(encoding="utf-8").splitlines() == expected
    assert game_queue.read().entries == ()
