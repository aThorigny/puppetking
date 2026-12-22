"""Offline unit tests for CK3 shortcut parsing and Game.shortcut()."""

from __future__ import annotations

from pathlib import Path

import pytest

from puppetking import keys as keys_mod
from puppetking import shortcuts as shortcuts_mod
from puppetking.debug_log import DebugLog
from puppetking.game import Game, PilotError
from puppetking.guardian import Guardian
from puppetking.keys import WindowMessages
from puppetking.shortcuts import read_shortcuts


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class _FakeStoppedProcess:
    pid = 0
    returncode = 0

    def poll(self):
        return 0


class _FakeRunningProcess:
    pid = 4242
    returncode = None

    def poll(self):
        return None


def test_read_shortcuts(tmp_path):
    path = tmp_path / "shortcuts.shortcuts"
    _write(
        path,
        """# Leading comment

        character_window = "F1"  # character sheet
        hud_culture = "alt+t"
        screenshot_map = "shift+F11"
        close_window = "ESCAPE"
        # repeated name: first value must win
        hud_culture = "ctrl+k"
        """,
    )
    table = read_shortcuts(path)
    assert table == {
        "character_window": "F1",
        "hud_culture": "alt+t",
        "screenshot_map": "shift+F11",
        "close_window": "ESCAPE",
    }


def test_game_shortcut_unknown_name(tmp_path, monkeypatch):
    user_dir = tmp_path / "ck3"
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeStoppedProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    fake_file = tmp_path / "shortcuts.shortcuts"
    monkeypatch.setattr(shortcuts_mod, "shortcuts_file", lambda: fake_file)
    monkeypatch.setattr(
        shortcuts_mod,
        "read_shortcuts",
        lambda _: {
            "hud_culture": "alt+t",
            "hud_faith": "alt+r",
            "character_window": "F1",
        },
    )
    with pytest.raises(PilotError) as exc_info:
        game.shortcut("hud_cultur")
    assert "hud_culture" in str(exc_info.value)


def test_game_shortcut_shift_raises_pilot_error(tmp_path, monkeypatch):
    calls: list[tuple[int, int, int, int]] = []

    class _FakeUser32:
        def MapVirtualKeyW(self, code: int, mode: int) -> int:
            return 0x10

        def PostMessageW(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            calls.append((hwnd, msg, wparam, lparam))
            return 1

    monkeypatch.setattr(keys_mod, "user32", _FakeUser32())
    monkeypatch.setattr(keys_mod.time, "sleep", lambda _: None)

    user_dir = tmp_path / "ck3"
    guardian = Guardian(user_dir, tmp_path / "backups")
    game = Game(
        _FakeRunningProcess(), DebugLog(tmp_path / "debug.log"), guardian, tmp_path / "out", None
    )
    game._keys = WindowMessages(hwnd=999, pause=0.0)
    fake_file = tmp_path / "shortcuts.shortcuts"
    monkeypatch.setattr(shortcuts_mod, "shortcuts_file", lambda: fake_file)
    monkeypatch.setattr(
        shortcuts_mod,
        "read_shortcuts",
        lambda _: {"map_mode_dejure_duchies": "shift+Q"},
    )

    with pytest.raises(PilotError) as exc_info:
        game.shortcut("map_mode_dejure_duchies")
    assert "map_mode_dejure_duchies" in str(exc_info.value)
    assert "Shift" in str(exc_info.value)
    assert calls == []
    assert game._shortcuts_sent == 1  # part of a refused combination may have been sent
