"""Offline unit tests for window keystroke posting."""

from __future__ import annotations

import pytest

from puppetking import keys as keys_mod
from puppetking.keys import (
    SC_ALT,
    SC_CTRL,
    VK_CONTROL,
    VK_MENU,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_SYSKEYDOWN,
    WM_SYSKEYUP,
    WindowMessages,
)


def test_combo(monkeypatch):
    calls: list[tuple[int, int, int, int]] = []
    sc_by_vk = {ord("T"): 0x14, ord("Z"): 0x2C}
    vk_by_sc = {0x3B: 0x70}

    class _FakeUser32:
        def MapVirtualKeyW(self, code: int, mode: int) -> int:
            if mode == 0:
                return sc_by_vk[code]
            if mode == 3:
                return vk_by_sc[code]
            raise AssertionError(f"unexpected mode: {mode}")

        def PostMessageW(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            calls.append((hwnd, msg, wparam, lparam))
            return 1

    monkeypatch.setattr(keys_mod, "user32", _FakeUser32())
    monkeypatch.setattr(keys_mod.time, "sleep", lambda _: None)

    km = WindowMessages(hwnd=999, pause=0.0)

    # alt+t
    km.combo("alt+t")
    assert len(calls) == 4
    assert calls[0] == (999, WM_SYSKEYDOWN, VK_MENU, 1 | (SC_ALT << 16) | (1 << 29))
    assert calls[1] == (999, WM_SYSKEYDOWN, ord("T"), 1 | (0x14 << 16) | (1 << 29))
    assert calls[2] == (
        999,
        WM_SYSKEYUP,
        ord("T"),
        1 | (0x14 << 16) | (1 << 29) | (1 << 30) | (1 << 31),
    )
    assert calls[3] == (
        999,
        WM_KEYUP,
        VK_MENU,
        1 | (SC_ALT << 16) | (1 << 30) | (1 << 31),
    )

    # F1
    calls.clear()
    km.combo("F1")
    assert len(calls) == 2
    assert calls[0][1] == WM_KEYDOWN
    assert (calls[0][3] >> 16) & 0xFF == 0x3B
    assert calls[1][1] == WM_KEYUP
    assert (calls[1][3] >> 16) & 0xFF == 0x3B

    # ctrl+z
    calls.clear()
    km.combo("ctrl+z")
    assert len(calls) == 4
    assert calls[0][:3] == (999, WM_KEYDOWN, VK_CONTROL)
    assert (calls[0][3] >> 16) & 0xFF == SC_CTRL
    assert calls[1][:3] == (999, WM_KEYDOWN, ord("Z"))
    assert calls[2][:3] == (999, WM_KEYUP, ord("Z"))
    assert calls[3][:3] == (999, WM_KEYUP, VK_CONTROL)

    # alt+unknown
    with pytest.raises(ValueError):
        km.combo("alt+unknown")


def test_extended_keys_bit_24(monkeypatch):
    calls: list[tuple[int, int, int, int]] = []
    vk_by_sc = {0x3B: 0x70, 0x49: 0x21, 0x51: 0x22}

    class _FakeUser32:
        def MapVirtualKeyW(self, code: int, mode: int) -> int:
            if mode == 3:
                return vk_by_sc[code]
            raise AssertionError(f"unexpected mode: {mode}")

        def PostMessageW(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            calls.append((hwnd, msg, wparam, lparam))
            return 1

    monkeypatch.setattr(keys_mod, "user32", _FakeUser32())
    monkeypatch.setattr(keys_mod.time, "sleep", lambda _: None)

    km = WindowMessages(hwnd=999, pause=0.0)

    # PAGE_DOWN via combo: bit 24 set on both key down and key up
    km.combo("PAGE_DOWN")
    assert len(calls) == 2
    assert calls[0][1] == WM_KEYDOWN
    assert calls[1][1] == WM_KEYUP
    assert calls[0][3] & (1 << 24)
    assert calls[1][3] & (1 << 24)

    # F1 via combo: bit 24 not set
    calls.clear()
    km.combo("F1")
    assert len(calls) == 2
    assert not (calls[0][3] & (1 << 24))
    assert not (calls[1][3] & (1 << 24))

    # PAGE_UP via key(0x49): bit 24 set on both messages
    calls.clear()
    km.key(0x49)
    assert len(calls) == 2
    assert calls[0][1] == WM_KEYDOWN
    assert calls[1][1] == WM_KEYUP
    assert calls[0][3] & (1 << 24)
    assert calls[1][3] & (1 << 24)


def test_combo_shift_rejected(monkeypatch):
    calls: list[tuple[int, int, int, int]] = []

    class _FakeUser32:
        def MapVirtualKeyW(self, code: int, mode: int) -> int:
            return 0x10

        def PostMessageW(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            calls.append((hwnd, msg, wparam, lparam))
            return 1

    monkeypatch.setattr(keys_mod, "user32", _FakeUser32())
    monkeypatch.setattr(keys_mod.time, "sleep", lambda _: None)

    km = WindowMessages(hwnd=999, pause=0.0)

    with pytest.raises(ValueError, match="Shift"):
        km.combo("shift+Q")
    assert calls == []

    with pytest.raises(ValueError, match="Shift"):
        km.combo("ctrl+shift+P")
    assert calls == []


def test_the_default_console_key_is_the_one_of_the_options():
    from puppetking.console_key import DEFAULT_CONSOLE_SCANCODE

    assert keys_mod.SC_CONSOLE == DEFAULT_CONSOLE_SCANCODE == 0x29


def test_only_backspace_has_a_shorter_pause(monkeypatch):
    class _FakeUser32:
        def MapVirtualKeyW(self, code: int, mode: int) -> int:
            return code

        def PostMessageW(self, *_args) -> int:
            return 1

    pauses: list[float] = []
    monkeypatch.setattr(keys_mod, "user32", _FakeUser32())
    monkeypatch.setattr(keys_mod.time, "sleep", pauses.append)
    km = WindowMessages(hwnd=999)

    km.key(keys_mod.SC_BACKSPACE)
    assert pauses == [0.001, 0.001]

    pauses.clear()
    km.key(keys_mod.SC_ENTER)
    km.key(keys_mod.SC_ESCAPE)
    km.key(0x29)
    km.text("gold")
    assert pauses == [0.03] * 10
