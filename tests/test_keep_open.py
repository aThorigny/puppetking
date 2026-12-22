"""Waiting for the player after a failure."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from puppetking import keep_open


class Game:
    """A game that quits by itself after ``polls`` checks."""

    def __init__(self, polls: int) -> None:
        self.left = polls
        self.process = types.SimpleNamespace(poll=self._poll, pid=1)

    def _poll(self) -> int | None:
        self.left -= 1
        return None if self.left >= 0 else 0


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(keep_open.time, "sleep", lambda _s: None)


def _wait(monkeypatch, polls: int = 100, keys: list[bool] | None = None):
    said: list[str] = []
    monkeypatch.setattr(keep_open, "_has_keyboard", lambda: keys is not None)
    monkeypatch.setattr(keep_open, "_enter_pressed", lambda: keys.pop(0))
    kept = keep_open.wait(Game(polls), "t.py::test_a", said.append)
    return kept, "\n".join(said)


def test_enter_ends_the_wait(monkeypatch):
    # The first True is an Enter pressed before the question: it does not count.
    keys = [True, False, True]
    kept, said = _wait(monkeypatch, keys=keys)
    assert kept.ended_by == "you pressed Enter"
    assert kept.test == "t.py::test_a"
    assert keys == []
    assert "press Enter here or quit the game" in said


def test_quitting_the_game_ends_the_wait_without_a_terminal(monkeypatch):
    kept, said = _wait(monkeypatch, polls=3)
    assert kept.ended_by == "you quit the game"
    assert "Enter" not in said


def test_ctrl_c_ends_the_wait_without_an_error(monkeypatch):
    def interrupt(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(keep_open.time, "sleep", interrupt)
    kept, _said = _wait(monkeypatch)
    assert kept.ended_by == "you pressed Ctrl+C"


def test_a_run_nobody_watches_ends_after_the_limit(monkeypatch):
    clock = iter(range(0, 10_000_000, 60))  # one minute per look at the clock
    monkeypatch.setattr(keep_open.time, "monotonic", lambda: next(clock))
    kept, said = _wait(monkeypatch, polls=10_000, keys=[False] * 100)
    assert kept.ended_by == "the 30-minute limit"
    assert kept.seconds >= keep_open.LIMIT_SECONDS
    assert "closed in 30 minutes" in said


def test_enter_pressed_reads_every_waiting_key(monkeypatch):
    typed = list("ab\rc")
    console = types.SimpleNamespace(kbhit=lambda: bool(typed), getwch=lambda: typed.pop(0))
    monkeypatch.setitem(sys.modules, "msvcrt", console)
    assert keep_open._enter_pressed()
    assert typed == []
    assert not keep_open._enter_pressed()


def test_no_keyboard_without_standard_input(monkeypatch):
    monkeypatch.setattr(keep_open.sys, "stdin", None)
    assert keep_open._has_keyboard() is False


def test_guard_watches_the_game_and_its_backup(monkeypatch, tmp_path: Path):
    seen = []
    monkeypatch.setattr(keep_open.restore_watch, "start", lambda watch: seen.append(watch))
    game = types.SimpleNamespace(
        process=types.SimpleNamespace(pid=42),
        guardian=types.SimpleNamespace(user_dir=tmp_path / "u", backup_dir=tmp_path / "o" / "b"),
        output=tmp_path / "o",
    )
    assert keep_open.guard(game) is None
    (watch,) = seen
    assert watch.game_pid == 42
    assert watch.user_dir == str((tmp_path / "u").resolve())
    assert watch.backup_dir == str((tmp_path / "o" / "b").resolve())
