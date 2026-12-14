"""Offline unit tests for bounded mouse loans."""

from __future__ import annotations

import threading
import time
from typing import ClassVar

import pytest

from puppetking import mouse as mouse_mod
from puppetking.game import PilotError
from puppetking.mouse import Mouse


class _FakeHooks:
    """In-memory replacement for Windows low-level mouse/keyboard hooks."""

    instances: ClassVar[list[_FakeHooks]] = []
    initial_last_activity: ClassVar[float] = 0.0

    def __init__(self):
        self.active = False
        self.blocked = 0
        self.aborted = False
        self.ok = True
        self.closed = False
        self.last_activity = self.initial_last_activity
        _FakeHooks.instances.append(self)

    def close(self) -> None:
        self.active = False
        self.closed = True


def _wire_fake_mouse(
    monkeypatch,
    start: tuple[int, int] = (500, 300),
    client_origin: tuple[int, int] = (10, 40),
    size: tuple[int, int] = (1920, 1080),
):
    state = {
        "cursor": start,
        "messages": [],
        "beeps": 0,
    }

    def fake_pos() -> tuple[int, int]:
        return state["cursor"]

    def fake_set(x: int, y: int) -> None:
        state["cursor"] = (x, y)

    def fake_client_to_screen(hwnd: int, x: int, y: int) -> tuple[int, int]:
        return client_origin[0] + x, client_origin[1] + y

    def fake_client_size(hwnd: int) -> tuple[int, int]:
        return size

    def fake_post(hwnd: int, msg: int, wparam: int, lparam: int) -> None:
        state["messages"].append((hwnd, msg, wparam, lparam))

    def fake_beep() -> None:
        state["beeps"] += 1

    monkeypatch.setattr(mouse_mod, "cursor_position", fake_pos)
    monkeypatch.setattr(mouse_mod, "set_cursor_position", fake_set)
    monkeypatch.setattr(mouse_mod, "client_to_screen", fake_client_to_screen)
    monkeypatch.setattr(mouse_mod, "client_size", fake_client_size)
    monkeypatch.setattr(mouse_mod, "post_message", fake_post)
    monkeypatch.setattr(mouse_mod, "beep", fake_beep)
    return state


def test_mouse_keyboard_only(monkeypatch):
    _FakeHooks.instances.clear()
    _wire_fake_mouse(monkeypatch)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="keyboard_only", log=notes.append)
    with pytest.raises(PilotError), m.borrow("click portrait"):
        pass
    assert any("refused" in note for note in notes)
    assert _FakeHooks.instances == []


def test_mouse_autonomous_restores_cursor_on_error(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(500, 300), client_origin=(10, 40))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with pytest.raises(RuntimeError, match="error in block"), m.borrow(
        "hover gold", max_duration=2.0
    ) as loan:
        loan.move(100, 200)
        assert state["cursor"] == (110, 240)
        raise RuntimeError("error in block")

    assert state["cursor"] == (500, 300)
    assert len(_FakeHooks.instances) == 1
    assert _FakeHooks.instances[0].active is False
    assert any("loan:" in note for note in notes)


def test_mouse_safety_timer_cuts_lock(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(400, 250))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("timer test", max_duration=0.2) as loan:
        time.sleep(0.5)
        assert _FakeHooks.instances[0].active is False
        with pytest.raises(PilotError):
            loan.click(10, 20)

    assert state["cursor"] == (400, 250)
    assert any("cut after max_duration" in note for note in notes)


def test_mouse_shared_activity_and_pause(monkeypatch):
    _FakeHooks.instances.clear()
    _wire_fake_mouse(monkeypatch)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)

    # Case 1: recent physical mouse activity blocks the loan.
    _FakeHooks.initial_last_activity = time.monotonic()
    active_notes: list[str] = []
    m_active = Mouse(
        hwnd=123,
        policy="shared",
        log=active_notes.append,
        idle=2.0,
        max_wait=0.3,
        warning=0.1,
    )
    with pytest.raises(PilotError), m_active.borrow("click portrait"):
        pass

    # Case 2: mouse idle, then Pause pressed during the warning window.
    _FakeHooks.instances.clear()
    _FakeHooks.initial_last_activity = 0.0
    pause_notes: list[str] = []
    m_pause = Mouse(
        hwnd=123,
        policy="shared",
        log=pause_notes.append,
        idle=0.1,
        max_wait=1.0,
        warning=0.5,
    )

    def _press_pause_on_beep() -> None:
        hooks = _FakeHooks.instances[-1]
        t = threading.Timer(0.05, setattr, args=(hooks, "aborted", True))
        t.daemon = True
        t.start()

    monkeypatch.setattr(mouse_mod, "beep", _press_pause_on_beep)
    with pytest.raises(PilotError, match="refused by user"), m_pause.borrow("click portrait"):
        pass
    assert any("refused by user" in note for note in pause_notes)


def test_mouse_borrow_parks_pointer_when_origin_inside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 34)
    assert any("loan: pointer parked at (500, 34)" in note for note in notes)


def test_mouse_borrow_ignores_park_when_origin_outside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(20, 20), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (20, 20)
    assert not any("parked" in note for note in notes)


def test_mouse_borrow_without_park_restores_origin_inside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("click button", max_duration=2.0) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 300)
    assert not any("parked" in note for note in notes)
