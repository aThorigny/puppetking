"""Tests for the full paths of the Windows tools."""

from __future__ import annotations

import subprocess

import pytest

from puppetking import game
from puppetking.system_tool import system_tool


@pytest.mark.parametrize(
    ("root", "expected"),
    [
        (r"D:\Win", r"D:\Win\System32\taskkill.exe"),
        ("", r"C:\Windows\System32\taskkill.exe"),
    ],
)
def test_full_path_in_the_system_folder(monkeypatch, root, expected):
    monkeypatch.setenv("SystemRoot", root)
    assert system_tool("taskkill") == expected


def test_tasklist_is_started_with_its_full_path(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout="ck3.exe 4242")

    monkeypatch.setattr(game.subprocess, "run", run)
    assert game.is_game_running()
    assert calls[0][0] == system_tool("tasklist")




@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ([(0, "INFO: No tasks are running")], False),
        ([(0, "ck3.exe   4242 Console")], True),
        ([(1, ""), (0, "")], False),
        ([(1, "")] * 3, True),
    ],
)
def test_no_answer_from_windows_may_be_a_running_game(monkeypatch, answers, expected):
    """A restoration that nobody asked for must be sure that no game is running."""
    left = [subprocess.CompletedProcess([], code, stdout=text) for code, text in answers]
    monkeypatch.setattr(game.subprocess, "run", lambda *args, **kwargs: left.pop(0))
    monkeypatch.setattr(game.time, "sleep", lambda _: None)
    assert game.game_may_be_running() is expected
    assert left == []


@pytest.mark.parametrize(
    ("listed", "expected"),
    [
        ("INFO: No tasks are running", False),
        ("\nck3.exe      4242 Console      1  3,512,040 K\n", False),
        ("\nck3.exe      4243 Console      1  3,512,040 K\n", True),
        ("\nck3.exe      4242 Console   1  8 K\nCK3.EXE   77 Console   1  9 K\n", True),
        ("ck3.exe in a form not known", True),
    ],
)
def test_the_game_that_has_just_ended_is_told_from_another_one(monkeypatch, listed, expected):
    done = subprocess.CompletedProcess([], 0, stdout=listed)
    monkeypatch.setattr(game.subprocess, "run", lambda *args, **kwargs: done)
    assert game.is_another_game_running(4242) is expected
    assert game.another_game_may_be_running(4242) is expected


def test_no_answer_from_windows_may_be_another_game(monkeypatch):
    failed = subprocess.CompletedProcess([], 1, stdout="")
    monkeypatch.setattr(game.subprocess, "run", lambda *args, **kwargs: failed)
    monkeypatch.setattr(game.time, "sleep", lambda _: None)
    assert game.another_game_may_be_running(4242)


def test_a_failed_tasklist_is_not_taken_for_a_closed_game(monkeypatch):
    def run(args, **kwargs):
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="ERROR: not available\n")

    monkeypatch.setattr(game.subprocess, "run", run)
    with pytest.raises(game.PilotError, match=r"cannot tell .* code 1 \(ERROR: not available\)"):
        game.is_game_running()
