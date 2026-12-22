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

    def fake_post(hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        state["messages"].append((hwnd, msg, wparam, lparam))
        return True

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

    assert m.loan_changes == 2  # one start, one end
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


def test_mouse_borrow_posts_mouseleave_when_parked_outside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    leave_msgs = [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSELEAVE]
    assert leave_msgs == [(123, mouse_mod.WM_MOUSELEAVE, 0, 0)]
    assert any(
        "loan: pointer left the client area, WM_MOUSELEAVE posted" in note for note in notes
    )


def test_mouse_borrow_skips_mouseleave_when_clamped_inside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(0, 0), size=(800, 600)
    )

    def clamped_set(x: int, y: int) -> None:
        state["cursor"] = (x, max(0, y))

    monkeypatch.setattr(mouse_mod, "set_cursor_position", clamped_set)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(500, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 0)
    assert not any(msg[1] == mouse_mod.WM_MOUSELEAVE for msg in state["messages"])
    assert any("loan: pointer parked at (500, 0)" in note for note in notes)
    assert not any("WM_MOUSELEAVE" in note for note in notes)


def test_mouse_borrow_skips_mouseleave_when_origin_outside_client(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(20, 20), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert not any(msg[1] == mouse_mod.WM_MOUSELEAVE for msg in state["messages"])
    assert not any("WM_MOUSELEAVE" in note for note in notes)


def test_mouse_borrow_skips_mouseleave_without_park(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("click button", max_duration=2.0) as loan:
        loan.move(200, 100)

    assert not any(msg[1] == mouse_mod.WM_MOUSELEAVE for msg in state["messages"])
    assert not any("WM_MOUSELEAVE" in note for note in notes)


def test_mouse_borrow_logs_and_continues_when_mouseleave_fails(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    original_post = mouse_mod.post_message

    def failing_mouseleave(hwnd: int, msg: int, wparam: int, lp: int) -> bool:
        if msg == mouse_mod.WM_MOUSELEAVE:
            raise OSError("post failed")
        return original_post(hwnd, msg, wparam, lp)

    monkeypatch.setattr(mouse_mod, "post_message", failing_mouseleave)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 34)
    assert _FakeHooks.instances[0].active is False
    assert any("loan: pointer parked at (500, 34)" in note for note in notes)
    assert any("loan: WM_MOUSELEAVE failed: post failed" in note for note in notes)
    assert any("loan: reload: click Load;" in note for note in notes)


def test_mouse_borrow_logs_when_mouseleave_is_refused(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(
        monkeypatch, start=(500, 300), client_origin=(100, 50), size=(800, 600)
    )
    original_post = mouse_mod.post_message

    def refusing_mouseleave(hwnd: int, msg: int, wparam: int, lp: int) -> bool:
        if msg == mouse_mod.WM_MOUSELEAVE:
            return False
        return original_post(hwnd, msg, wparam, lp)

    monkeypatch.setattr(mouse_mod, "post_message", refusing_mouseleave)
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    notes: list[str] = []
    m = Mouse(hwnd=123, policy="autonomous", log=notes.append)

    with m.borrow("reload: click Load", max_duration=2.0, park=(400, -16)) as loan:
        loan.move(200, 100)

    assert state["cursor"] == (500, 34)
    assert any("loan: WM_MOUSELEAVE failed: PostMessageW refused it" in note for note in notes)
    assert not any("WM_MOUSELEAVE posted" in note for note in notes)


def test_loan_scroll_down_and_up_uses_screen_coords_and_wheel_delta(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(500, 300), client_origin=(10, 40))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    monkeypatch.setattr(mouse_mod.time, "sleep", lambda _: None)
    m = Mouse(hwnd=123, policy="autonomous", log=lambda _: None)

    expected_screen_lp = mouse_mod.lparam(110, 240)
    expected_down_wp = ((-mouse_mod.WHEEL_DELTA) & 0xFFFF) << 16
    expected_up_wp = (mouse_mod.WHEEL_DELTA & 0xFFFF) << 16

    with m.borrow("scroll down", max_duration=2.0) as loan:
        loan.scroll(100, 200, 3)

    wheel_down = [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSEWHEEL]
    assert len(wheel_down) == 3
    assert all(
        msg == (123, mouse_mod.WM_MOUSEWHEEL, expected_down_wp, expected_screen_lp)
        for msg in wheel_down
    )
    assert expected_down_wp == 0xFF880000
    assert expected_screen_lp != mouse_mod.lparam(100, 200)

    state["messages"].clear()
    with m.borrow("scroll up", max_duration=2.0) as loan:
        loan.scroll(100, 200, -1)

    wheel_up = [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSEWHEEL]
    assert wheel_up == [(123, mouse_mod.WM_MOUSEWHEEL, expected_up_wp, expected_screen_lp)]
    assert expected_up_wp == 0x00780000


def test_loan_scroll_zero_posts_nothing(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(500, 300), client_origin=(10, 40))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)
    monkeypatch.setattr(mouse_mod.time, "sleep", lambda _: None)
    m = Mouse(hwnd=123, policy="autonomous", log=lambda _: None)

    with m.borrow("scroll noop", max_duration=2.0) as loan:
        loan.scroll(100, 200, 0)

    assert state["messages"] == []


def test_loan_scroll_raises_when_loan_expires_between_notches(monkeypatch):
    _FakeHooks.instances.clear()
    state = _wire_fake_mouse(monkeypatch, start=(500, 300), client_origin=(10, 40))
    monkeypatch.setattr(Mouse, "hooks_cls", _FakeHooks)

    def _expire_between_notches(seconds: float) -> None:
        if seconds == 0.05:
            _FakeHooks.instances[0].active = False

    monkeypatch.setattr(mouse_mod.time, "sleep", _expire_between_notches)
    m = Mouse(hwnd=123, policy="autonomous", log=lambda _: None)

    with m.borrow("scroll cut", max_duration=2.0) as loan, pytest.raises(PilotError):
        loan.scroll(100, 200, 3)

    wheel_msgs = [msg for msg in state["messages"] if msg[1] == mouse_mod.WM_MOUSEWHEEL]
    assert len(wheel_msgs) == 1
