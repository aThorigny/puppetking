"""Tests for ``python -m puppetking queue``."""

from __future__ import annotations

import json

import pytest

from puppetking import __main__ as main_mod
from puppetking import game as game_mod
from puppetking import game_queue, queue_cli
from puppetking.game_queue import PLAYING, RESERVED, WAITING, Entry
from puppetking.guardian import ProcessId


@pytest.fixture(autouse=True)
def games(monkeypatch) -> list[bool]:
    """Answers of Windows about a running game; the last one stays."""
    answers = [False]
    monkeypatch.setattr(
        game_mod, "is_game_running", lambda: answers.pop(0) if len(answers) > 1 else answers[0]
    )
    monkeypatch.setattr(game_mod, "is_another_game_running", lambda pid: True)
    monkeypatch.setattr(queue_cli.time, "sleep", lambda seconds: None)
    return answers


def add(what: str, state: str = WAITING, **fields) -> None:
    now = game_queue._now()
    fields.setdefault("seen", now)
    with game_queue._changing() as change:
        change.entries.append(
            Entry(change.new_id(), state, what, now - 120, ProcessId.current(), **fields)
        )


def queue(*args: str) -> int:
    return main_mod.main(["queue", *args])


def test_a_free_game(capsys):
    assert queue() == 0
    assert capsys.readouterr().out == "The game is free.\n"


def test_who_plays_and_who_waits(capsys):
    now = game_queue._now()
    add("pytest (save A)", PLAYING, started=now - 60, expected=660.0)
    add("my_script.py", expected=120.0, at_least=True)
    add("frozen.py", seen=now - 600)
    assert queue() == 0
    lines = capsys.readouterr().out.splitlines()
    assert "in use by pytest (save A) for 1 min, about 10 min left. (process " in lines[0]
    assert lines[1:] == [
        "Waiting, in this order:",
        "  2: my_script.py, for 2 min, needs at least 2 min",
        "  3: frozen.py, for 2 min, gives no sign of life: the next one passes it",
    ]


def test_the_game_of_the_player(capsys, games):
    games[:] = [True]
    assert queue() == 0
    assert "probably by the player" in capsys.readouterr().out
    assert queue("--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["opened_by_the_player"] is True and data["free"] is False


def test_reserve_then_release(capsys):
    assert queue("reserve", "--minutes", "30") == 0
    out = capsys.readouterr().out
    assert "reserved for the player until" in out and "No game is open." in out
    entry = game_queue.read().reserved
    assert entry.state == RESERVED and 1790 < entry.until - game_queue._now() <= 1800
    assert queue() == 0
    assert "queue release" in capsys.readouterr().out
    assert queue("release") == 0
    assert capsys.readouterr().out == "Reservation ended.\n"
    assert queue("release") == 0
    assert "no reservation" in capsys.readouterr().out


def test_reserve_and_wait_for_the_game(capsys, games):
    games[:] = [True, True, False]
    assert queue("reserve", "--wait") == 0
    out = capsys.readouterr().out
    assert out.count("probably by the player") == 1
    assert "The game is yours." in out


def test_the_game_is_not_yours_before_the_files_are_back(capsys, monkeypatch):
    answers = ["closed, but not ready"] * 2 + [None]
    monkeypatch.setattr(game_mod, "being_put_back", lambda: answers.pop(0))
    assert queue("reserve", "--wait") == 0
    out = capsys.readouterr().out
    assert out.count("The game is closed, but not ready.") == 1 and answers == []
    assert "The game is yours." in out


def test_ctrl_c_while_waiting_keeps_the_reservation(capsys, games, monkeypatch):
    games[:] = [True]

    def stop(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(queue_cli.time, "sleep", stop)
    assert queue("reserve", "--wait") == 130
    assert "The reservation stays" in capsys.readouterr().out
    assert game_queue.read().reserved is not None


def test_first(capsys):
    add("one")
    add("two")
    assert queue("first", "2") == 0
    assert capsys.readouterr().out == "two goes next.\n"
    assert [entry.what for entry in game_queue.read().entries] == ["two", "one"]
    assert queue("first", "9") == 1
    assert "number 9" in capsys.readouterr().err


@pytest.mark.parametrize("minutes", ["0", "-5", "1441", "nan", "soon"])
def test_minutes_that_make_no_sense(capsys, minutes):
    with pytest.raises(SystemExit):
        queue("reserve", f"--minutes={minutes}")
    assert "up to 1440" in capsys.readouterr().err


def test_a_queue_that_cannot_be_written(capsys, monkeypatch, tmp_path):
    blocked = tmp_path / "a file"
    blocked.write_text("", encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(blocked))
    assert queue("reserve") == 1
    assert "error:" in capsys.readouterr().err
